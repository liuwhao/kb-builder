"""Real Tk editing and URI serialization for PostgreSQL's connection fields."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    tk = None


@unittest.skipIf(tk is None, "Tkinter unavailable")
class PGAddressDialogTests(unittest.TestCase):
    def test_connection_editor_cancel_unchanged_validation_and_ipv6_update(self):
        from ragflow_kb_builder.desktop import Workbench
        from ragflow_kb_builder.desktop_profiles import default_profile
        try:
            with patch.object(tk.Tk, "readprofile"):
                root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.attributes("-alpha", 0)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        app = Workbench(root, Path(temp.name))
        start = "postgres://reader@localhost/db?sslmode=prefer"
        profile = default_profile("pgvector")
        profile.base_url, profile.api_key = start, "fake-db-secret"
        profile.embedding_api_key = "fake-embedding-secret"
        app.loaded["pgvector"] = profile, False
        app._apply_profile(profile)
        app.navigate(1)
        root.geometry("790x610+0+0")
        root.update()

        def children(node):
            for child in node.winfo_children():
                yield child
                yield from children(child)

        def click(node, caption):
            button = next(w for w in children(node) if isinstance(w, ttk.Button) and w.cget("text") == caption)
            button.invoke()
            root.update()

        def open_editor():
            click(root, "分项填写…")
            win = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
            return win, [w for w in children(win) if isinstance(w, ttk.Entry)]

        def write(widget, value):
            widget.delete(0, "end")
            widget.insert(0, value)

        win, entries = open_editor()
        self.assertEqual([w.get() for w in entries], ["localhost", "5432", "db", "reader", "prefer"])
        write(entries[0], "elsewhere")
        click(win, "取消")
        self.assertEqual((app.fields["base_url"].get(), app.fields["api_key"].get()), (start, "fake-db-secret"))
        win, _ = open_editor()
        click(win, "应用地址")
        self.assertEqual((app.fields["base_url"].get(), app.fields["api_key"].get()), (start, "fake-db-secret"))
        win, (host, port, db, user, ssl) = open_editor()
        write(host, "[2001:db8::10]")
        write(port, "65536")
        write(db, "中文 知识库/测试")
        write(user, "读者@团队")
        ssl.set("verify-full")
        click(win, "应用地址")
        self.assertTrue(win.winfo_exists())
        self.assertEqual(app.fields["api_key"].get(), "fake-db-secret")
        self.assertTrue(any(isinstance(w, tk.Label) and "65535" in w.cget("text") for w in children(win)))
        write(port, "5434")
        click(win, "应用地址")
        self.assertFalse(win.winfo_exists())
        url = urlsplit(app.fields["base_url"].get())
        self.assertEqual((url.hostname, url.port, unquote(url.username), unquote(url.path[1:]), parse_qs(url.query)),
                         ("2001:db8::10", 5434, "读者@团队", "中文 知识库/测试", {"sslmode": ["verify-full"]}))
        self.assertEqual((app.fields["api_key"].get(), app.fields["embedding_api_key"].get()), ("", "fake-embedding-secret"))
        win, entries = open_editor()
        self.assertEqual([w.get() for w in entries],
                         ["2001:db8::10", "5434", "中文 知识库/测试", "读者@团队", "verify-full"])

    def test_build_validates_hosts_and_keeps_reserved_characters_inside_identifiers(self):
        from ragflow_kb_builder.desktop_pg_address import PGAddress
        for host in ("wrong/path", "operator@h", "127.0.0.1:6543", "host?sslmode=disable", "hi%2Fother"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                PGAddress(host=host).uri()
        values = PGAddress("fe80::1%5", "5432", "db?#%", "团队@读/者", "require")
        self.assertEqual(PGAddress.parse(values.uri()), values)
        self.assertIn("[fe80::1%255]", values.uri())
