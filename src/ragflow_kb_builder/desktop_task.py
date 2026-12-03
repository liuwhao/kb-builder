"""Deliver a dialog's background result on the Tk thread while the dialog is open."""

from queue import Empty, SimpleQueue
from threading import Thread


def background(window, work, receive):
    mailbox = SimpleQueue()
    delay = 8
    if not hasattr(window, "_worker_timers"):
        window._worker_timers = set()

        def cancel_all(event):
            if event.widget == window:
                for handle in window._worker_timers:
                    window.after_cancel(handle)
                window._worker_timers.clear()

        window.bind("<Destroy>", cancel_all, add="+")

    def run():
        try:
            mailbox.put((work(), None))
        except Exception as exc:
            mailbox.put((None, str(exc) or type(exc).__name__))

    def poll():
        nonlocal timer, delay
        window._worker_timers.discard(timer)
        try:
            result, error = mailbox.get_nowait()
        except Empty:
            timer = window.after(delay, poll)
            delay = min(delay * 2, 64)
            window._worker_timers.add(timer)
            return
        receive(result, error)

    Thread(target=run, daemon=True).start()
    # Fast excerpts are often ready by the next Tk turn. Back off for longer jobs.
    timer = window.after(0, poll)
    window._worker_timers.add(timer)


def on_idle(window, refresh):
    """Coalesce repeated text-variable changes into one redraw while the window is open."""
    handle = None

    def draw():
        nonlocal handle
        handle = None
        refresh()

    def schedule(*_):
        nonlocal handle
        if handle is None:
            handle = window.after_idle(draw)

    def close(event):
        if event.widget is window and handle is not None:
            window.after_cancel(handle)

    window.bind("<Destroy>", close, add="+")
    return schedule
