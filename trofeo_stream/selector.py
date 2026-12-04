"""Tk rectangle selection and an optional live zoom control."""

from __future__ import annotations

from contextlib import contextmanager
import math

from .video import Rect, ZOOM_MAX, ZOOM_MIN, validate_zoom


def _tk():
    try:
        import tkinter as tk
    except ImportError as exc:
        raise RuntimeError("Tk is required for graphical selection or live zoom. Install your Python Tk package.") from exc
    return tk


def select_region(image, bounds: Rect) -> Rect | None:
    from PIL import ImageTk

    tk = _tk()
    root = tk.Tk()
    root.title("Trofeo Stream · Select a region")
    try:
        width_limit = min(1400, max(400, int(root.winfo_screenwidth() * 0.85)))
        height_limit = min(900, max(200, int(root.winfo_screenheight() * 0.75)))
        image.thumbnail((width_limit, height_limit))
        scale_x = bounds.width / image.width
        scale_y = bounds.height / image.height
        preview = ImageTk.PhotoImage(image)
        canvas = tk.Canvas(root, width=image.width, height=image.height, highlightthickness=0, cursor="crosshair")
        canvas.create_image(0, 0, image=preview, anchor="nw")
        canvas.pack()
        tk.Label(root, text="Drag a rectangle on the preview. Enter to stream · Esc to cancel.").pack(padx=12, pady=9)
        outline = canvas.create_rectangle(0, 0, 0, 0, outline="#24ddff", width=2, state="hidden")
        start = None
        selected = None
        accepted = None

        def point(event):
            return min(image.width, max(event.x, 0)), min(image.height, max(event.y, 0))

        def begin(event):
            nonlocal start, selected
            start = point(event)
            selected = None
            canvas.coords(outline, *start, *start)
            canvas.itemconfigure(outline, state="normal")

        def drag(event):
            nonlocal selected
            if start is not None:
                x, y = point(event)
                l, r = sorted((start[0], x))
                t, b = sorted((start[1], y))
                canvas.coords(outline, l, t, r, b)
                left, right = math.floor(l * scale_x), min(bounds.width, math.ceil(r * scale_x))
                top, bottom = math.floor(t * scale_y), min(bounds.height, math.ceil(b * scale_y))
                if r > l and b > t:
                    selected = Rect(bounds.x + left, bounds.y + top, right - left, bottom - top)
                else:
                    selected = None

        def accept(_event):
            nonlocal accepted
            if selected is not None:
                accepted = selected
                root.quit()

        canvas.bind("<ButtonPress-1>", begin)
        canvas.bind("<B1-Motion>", drag)
        canvas.bind("<ButtonRelease-1>", drag)
        root.bind("<Return>", accept)
        root.bind("<Escape>", lambda _event: root.quit())
        root.protocol("WM_DELETE_WINDOW", root.quit)
        root.resizable(False, False)
        root.mainloop()
        return accepted
    finally:
        root.destroy()


@contextmanager
def zoom_controls(initial: float, unrestricted: bool):
    tk = _tk()
    root = tk.Tk()
    root.title("Trofeo Stream · Live zoom")
    root.resizable(False, False)
    try:
        running = True
        current = initial
        entry = tk.StringVar(value=f"{initial:g}")
        status = tk.StringVar()

        def apply():
            nonlocal current
            try:
                zoom = float(entry.get())
                validate_zoom(zoom, unrestricted)
                current = zoom
                status.set("")
            except ValueError as exc:
                status.set(str(exc))

        def stop():
            nonlocal running
            running = False
            root.withdraw()

        if unrestricted:
            tk.Label(root, text="Zoom (×)").pack()
            tk.Entry(root, textvariable=entry, width=12).pack(padx=12, pady=4)
            tk.Button(root, text="Apply", command=apply).pack()
            root.bind("<Return>", lambda _event: apply())
        else:
            def adjust(value):
                nonlocal current
                current = float(value)

            scale = tk.Scale(root, from_=ZOOM_MIN, to=ZOOM_MAX, resolution=0.01, orient="horizontal",
                             length=260, label="Zoom (×)", command=adjust)
            scale.set(initial)
            scale.pack(padx=12, pady=4)
        tk.Label(root, textvariable=status).pack(padx=8)
        tk.Button(root, text="Stop streaming", command=stop).pack(pady=(0, 8))
        root.bind("<Escape>", lambda _event: stop())
        root.protocol("WM_DELETE_WINDOW", stop)

        def update() -> float | None:
            root.update()
            return current if running else None

        yield update
    finally:
        root.destroy()
