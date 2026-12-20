"""What every page of Honkai Studio that paints itself (Paint, one canvas) shares.

A page draws its whole look into one picture (studio.look.Paint) and puts text, icons and entry
fields over it. Doing that again for every mouse move was what made the app feel slow, so here:

  present(p)        shows a finished Paint: the picture is refilled in place, text is replaced, entry fields
                    stay where they are (moved, not re-made)
  hover             a light overlay drawn on the canvas over the hot spot: moving the mouse never repaints
  double clicks     a quick second click is a click (Tk would otherwise eat it as a double-click)
  sliders           drag a value: only the knob and its preview move while dragging, one repaint at the end
  slide()           the next present() slides the new page in from the side; slide_in() slides the page as it is
                    (the shell, on a mode change: from below / above)
  in_background()   a slow picture (a template preview…) made in a thread, the page shown meanwhile
  keyboard          Tab / Shift+Tab move a focus ring through the hot spots, Enter / Space press the focused one;
                    Enter with nothing focused presses the page's main (yellow) button: self.primary_key, set while
                    painting. Only the canvas listens: entry fields keep their own Tab / Enter, and a key the page
                    binds itself (self.keys, e.g. Space in Music Video) is left to the page.

A page using it keeps self.cv (the canvas), self.k (screen scaling), self.hits [(box, fn, key)] in 96-dpi
units, and redraw() / redraw_later(). It calls init_canvas_page() after making its canvas.
"""
from __future__ import annotations

import colorsys
import threading
import time
import tkinter as tk
from types import SimpleNamespace

from PIL import Image, ImageChops, ImageDraw, ImageTk

SS = 3
SLIDE_MS = 190                    # how long a page takes to slide in
SLIDE_PX = 40                     # from how far (96-dpi units): panels start right of the sidebar


def _rr_overlay(w: int, h: int, r: int, fill, edge) -> Image.Image:
    big = Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
    ImageDraw.Draw(big).rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), r * SS, fill=fill, outline=edge,
                                          width=SS)
    return big.resize((w, h), Image.LANCZOS)


def hue_track(w: int, h: int, color: tuple | None, lo=-180, hi=180) -> Image.Image:
    """The bar of a hue slider: color turned by every value from lo to hi (a plain rainbow without a colour)."""
    base = color or (255, 64, 64)
    h0, l0, s0 = colorsys.rgb_to_hls(*(c / 255 for c in base))
    if color is None or s0 < 0.15:                 # grey letters: show the colours they could take
        l0, s0 = 0.55, 0.85
    l0, s0 = min(0.68, max(0.45, l0)), max(0.6, s0)  # dark or pale pictures: the bar still reads as colours
    row = Image.new("RGB", (w, 1))
    for x in range(w):
        deg = lo + (hi - lo) * x / max(1, w - 1)
        r, g, b = colorsys.hls_to_rgb((h0 + deg / 360) % 1.0, l0, s0)
        row.putpixel((x, 0), (int(r * 255), int(g * 255), int(b * 255)))
    bar = row.resize((w, h)).convert("RGBA")
    mask = Image.new("L", (w * SS, h * SS), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), h * SS // 2, fill=255)
    bar.putalpha(mask.resize((w, h), Image.LANCZOS))
    return bar


class CanvasPage:
    def init_canvas_page(self):
        self._img_item = None
        self._win_items: dict = {}           # widget -> canvas window item (kept between repaints)
        self._hover_item = None
        self._hover_pics: dict = {}
        self._hover_box = None
        self.drags: list = []                # (box, Slider) of this repaint
        self._drag = None
        self._slide = 0                      # -1 / 1: the next present() slides in from the left / right
        self._anim = None
        self._prev = None                    # last picture shown (the slide starts from it)
        self._kb_key = None                  # the hot spot the keyboard focus ring is on (its key)
        self._kb_item = None
        self.primary_key = None              # the page's main (yellow) button: Enter presses it
        self.cv.bind("<Double-Button-1>", self._cp_double, add="+")
        self.cv.bind("<ButtonPress-1>", self._cp_press, add="+")
        self.cv.bind("<B1-Motion>", self._cp_motion_drag, add="+")
        self.cv.bind("<ButtonRelease-1>", self._cp_release, add="+")
        self.cv.bind("<Leave>", lambda e: self.set_hover(None, None), add="+")
        # Tk sends the wheel to the widget under the pointer: over a field placed on the page (an Entry, a
        # sheet cell…) the canvas never saw it, so the page didn't scroll. Hand those on to the canvas.
        self.cv.bind_all("<MouseWheel>", self._cp_wheel_child, add="+")
        self.cv.bind("<Tab>", lambda e: self._kb_move(1), add="+")
        self.cv.bind("<Shift-Tab>", lambda e: self._kb_move(-1), add="+")
        self.cv.bind("<Return>", lambda e: self._kb_press("<Return>"), add="+")
        self.cv.bind("<KP_Enter>", lambda e: self._kb_press("<Return>"), add="+")
        self.cv.bind("<space>", lambda e: self._kb_press("<space>"), add="+")

    def _cp_wheel_child(self, e):
        cv = self.cv
        try:
            if not str(e.widget).startswith(str(cv) + ".") or not cv.winfo_ismapped():
                return
            cv.event_generate("<MouseWheel>", delta=e.delta,
                              x=e.x_root - cv.winfo_rootx(), y=e.y_root - cv.winfo_rooty())
        except tk.TclError:
            pass

    # ------------------------------------------------------------ showing a finished Paint
    def defer_paint(self) -> bool:
        """True while a slider is held: the page repaints once it is let go (a repaint mid-drag would move
        the knob back)."""
        if self._drag is not None and not getattr(self._drag, "live_repaint", False):
            self._repaint_after_drag = True
            return True
        return False

    def begin_paint(self):
        """Start of a repaint: forget the old hot spots, sliders and text (the picture stays until present)."""
        self.hits = []
        self.widgets = []
        self.drags = []
        self.primary_key = None
        cv = self.cv                                # everything but the picture, the fields, the overlays
        cv.addtag_all("old")
        for keep in ("bg", "w", "hover", "slide"):
            cv.dtag(keep, "old")
        cv.delete("old")

    def present(self, p, base=None):
        """Show p: refill the picture, place its text and the entry fields. base = the backdrop alone (the
        page's base picture), needed for the slide."""
        going = self._anim if self._anim is not None and self._anim.get("mode") else None
        if self._anim is not None:
            self._cp_finish_anim()
        same = base is not None and self._prev is not None and self._prev.size == p.img.size
        if self._slide and same:
            direction, self._slide = self._slide, 0
            self._cp_show(p.img)
            self._cp_place(p)
            self._cp_start_slide(p, base, direction)
        elif going is not None and same:            # repainted while a mode slides in: the new picture goes on sliding
            self._cp_show(p.img)
            self._cp_place(p)
            self._cp_start_slide(p, base, going["dir"], going["axis"], t0=going["t0"], mode=True)
        else:
            self._slide = 0
            self._cp_show(p.img)
            self._cp_place(p)
        self._prev = p.img
        self._shown = (p.img, list(getattr(p, "glass_boxes", [])), base) if base is not None else None
        self._cp_rehover()
        self._kb_after_paint()
        done = self.__dict__.get("_after_present")
        if done is not None and p.img.size == (self.cv.winfo_width(), self.cv.winfo_height()):
            del self._after_present                 # the shell waits for a picture of the right size before showing
            done()                                  # the mode

    def _cp_rehover(self):
        """After a repaint the thing under the mouse may have changed (a picker opened over the button clicked):
        the hover is looked up again where the mouse is, as if it had moved."""
        motion = getattr(self, "on_motion", None)
        if self._hover_item is not None:           # redrawn over the new picture (or not, if nothing is there)
            self.cv.delete(self._hover_item)
            self._hover_item = None
        try:
            x = self.cv.winfo_pointerx() - self.cv.winfo_rootx()
            y = self.cv.winfo_pointery() - self.cv.winfo_rooty()
            inside = 0 <= x < self.cv.winfo_width() and 0 <= y < self.cv.winfo_height()
        except tk.TclError:
            inside = False
        if motion is not None and inside and self._drag is None:
            motion(SimpleNamespace(x=x, y=y, widget=self.cv))
        elif self._hover_box is not None:          # keep the hover overlay over the new picture
            self._cp_draw_hover(self._hover_box)

    def _cp_show(self, img: Image.Image):
        photo = getattr(self, "_photo", None)
        if photo is not None and (photo.width(), photo.height()) == img.size:
            photo.paste(img)
        else:
            self._photo = ImageTk.PhotoImage(img)
        if self._img_item is None or not self.cv.find_withtag(self._img_item):
            self._img_item = self.cv.create_image(0, 0, image=self._photo, anchor="nw", tags=("bg",))
        else:
            self.cv.itemconfigure(self._img_item, image=self._photo)
            self.cv.coords(self._img_item, 0, 0)
        self.cv.tag_lower(self._img_item)

    def _cp_place(self, p):
        p.flush(self.cv)
        k, seen = self.k, set()
        for wdg, (x0, y0, x1, y1) in self.widgets:
            seen.add(wdg)
            item = self._win_items.get(wdg)
            if item is None or not self.cv.find_withtag(item):
                self._win_items[wdg] = self.cv.create_window(x0 * k, y0 * k, window=wdg, anchor="nw",
                                                             width=(x1 - x0) * k, height=(y1 - y0) * k,
                                                             tags=("w",))
            else:
                self.cv.coords(item, x0 * k, y0 * k)
                self.cv.itemconfigure(item, width=(x1 - x0) * k, height=(y1 - y0) * k, state="normal")
        for wdg, item in list(self._win_items.items()):
            if wdg not in seen:
                self.cv.delete(item)
                del self._win_items[wdg]

    def box_of(self, key):
        """The box of a hot spot (the last one with that key)."""
        if key is None:
            return None
        for box, fn, k in reversed(self.hits):
            if k == key:
                return box
        return None

    # ------------------------------------------------------------ hover: an overlay, never a repaint
    HOVER_SKIP = 520                       # boxes wider or taller than this (units) get no overlay

    def set_hover(self, key, box):
        if key == getattr(self, "_hover_key_now", None) and box == self._hover_box:
            if key is not None and self._hover_item is None and self._drag is None:
                self._cp_draw_hover(box)            # (a repaint took it away)
            return
        self._hover_key_now = key
        self._hover_box = box if key is not None else None
        if self._hover_item is not None:
            self.cv.delete(self._hover_item)
            self._hover_item = None
        if self._hover_box is not None and self._drag is None:
            self._cp_draw_hover(self._hover_box)

    def _cp_draw_hover(self, box):
        if self._hover_item is not None:
            self.cv.delete(self._hover_item)
            self._hover_item = None
        x0, y0, x1, y1 = box
        if x1 - x0 > self.HOVER_SKIP or y1 - y0 > self.HOVER_SKIP or x1 - x0 < 4 or y1 - y0 < 4:
            return
        k = self.k
        w, h = max(2, round((x1 - x0) * k)), max(2, round((y1 - y0) * k))
        round_ = abs(w - h) <= 3                     # round buttons: a circle
        r = min(w, h) // 2 if round_ or h <= 44 * k else round(14 * k)
        key = (w, h, r)
        pic = self._hover_pics.get(key)
        if pic is None:
            if len(self._hover_pics) > 80:
                self._hover_pics.clear()
            pic = self._hover_pics[key] = ImageTk.PhotoImage(
                _rr_overlay(w, h, r, (255, 255, 255, 30), (255, 255, 255, 70)))
        self._hover_item = self.cv.create_image(round(x0 * k), round(y0 * k), image=pic, anchor="nw",
                                                tags=("hover",))
        if self._img_item is not None:
            self.cv.tag_raise(self._hover_item, self._img_item)     # over the picture, under the text

    # ------------------------------------------------------------ clicks
    def _cp_double(self, e):
        """Tk sends a quick second click as a double-click only: a page that doesn't use double-clicks there
        gets it as a click."""
        sl = self._cp_slider_at(e)
        if sl is not None:
            if sl.reset is not None:
                sl.set(self, sl.reset)
            return
        handler = getattr(self, "on_double", None)
        if handler is None or handler(e) is False:
            self.on_click(e)

    # ------------------------------------------------------------ sliders
    def _cp_slider_at(self, e):
        x, y = e.x / self.k, e.y / self.k
        for (x0, y0, x1, y1), sl in reversed(self.drags):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return sl
        return None

    def _cp_press(self, e):
        self._kb_set(None)                          # the mouse takes over: no focus ring
        sl = self._cp_slider_at(e)
        if sl is None:
            return
        self._drag = sl
        self.set_hover(None, None)
        self.cv.focus_set()
        if hasattr(sl, "press_xy"):                 # a 2-D drag (an area drawn on a picture)
            sl.press_xy(self, e.x / self.k, e.y / self.k)
        else:
            sl.drag(self, e.x / self.k)

    def _cp_motion_drag(self, e):
        if self._drag is not None:
            if hasattr(self._drag, "drag_xy"):
                self._drag.drag_xy(self, e.x / self.k, e.y / self.k)
            else:
                self._drag.drag(self, e.x / self.k)

    def _cp_release(self, e):
        sl, self._drag = self._drag, None
        if sl is not None:
            sl.release(self)
        if getattr(self, "_repaint_after_drag", False):
            self._repaint_after_drag = False
            self.redraw_later()

    # ------------------------------------------------------------ slide in
    def slide(self, direction: int):
        """The next present() slides the page in: 1 from the right (a later step), -1 from the left."""
        self._slide = 1 if direction > 0 else -1

    def slide_in(self, direction: int, axis: str = "y") -> bool:
        """Slide the page's panels in as they are now, without a repaint (the shell, on a mode change: 1 from
        below, -1 from above). False when there is nothing to slide (no picture yet, or no backdrop given)."""
        shown = getattr(self, "_shown", None)
        if self._anim is not None:
            self._cp_finish_anim()
        if not shown or shown[0] is not self._prev:
            return False
        img, boxes, base = shown
        return self._cp_start_slide(SimpleNamespace(img=img, glass_boxes=boxes), base, 1 if direction > 0 else -1,
                                    axis, mode=True)

    def end_slide(self):
        """Stop a slide at once (its picture shown in place)."""
        if self._anim is not None:
            self._cp_finish_anim()

    def _cp_start_slide(self, p, base: Image.Image, direction: int, axis: str = "x", t0: float | None = None,
                        mode: bool = False) -> bool:
        """Each outer panel of the new page becomes its own opaque picture that slides in (with the text and
        fields over it); the backdrop, the title and the buttons stay. (No see-through picture: Tk is very
        slow with those at this size.) axis "x": from the side (a page of a mode), "y": from below / above (a
        mode change). t0: carry on a slide started then (the page was repainted meanwhile)."""
        k = self.k
        img = p.img
        boxes = [b for b in getattr(p, "glass_boxes", []) if (b[2] - b[0]) * (b[3] - b[1]) > (200 * k) ** 2]
        outer = [b for b in boxes if not any(o is not b and o[0] <= b[0] and o[1] <= b[1] and o[2] >= b[2]
                                             and o[3] >= b[3] for o in boxes)]
        outer = list(dict.fromkeys(outer))
        if not outer or base.size != img.size:
            return False
        under = img.copy()
        for b in outer:
            under.paste(base.crop(b), b[:2])
        self._cp_show(under)
        d = round(SLIDE_PX * k) * direction
        dx, dy = (d, 0) if axis == "x" else (0, d)
        items, photos = [], []
        for b in outer:
            ph = ImageTk.PhotoImage(img.crop(b).convert("RGB"))
            photos.append(ph)
            it = self.cv.create_image(b[0] + dx, b[1] + dy, image=ph, anchor="nw", tags=("slide",))
            self.cv.tag_raise(it, self._img_item)
            items.append(it)
        # the sidebar stays on top: a panel sliding in from the left passes under it, not over it
        sx = round(getattr(self, "SLIDE_FROM_X", 85) * k)
        side = ImageTk.PhotoImage(img.crop((0, 0, sx, img.height)).convert("RGB"))
        photos.append(side)
        still = self.cv.create_image(0, 0, image=side, anchor="nw", tags=("slide",))
        self.cv.tag_raise(still)
        for i in self.cv.find_withtag("t"):                 # the sidebar's icons and labels over it again
            c = self.cv.coords(i)
            if c and c[0] < sx:
                self.cv.tag_raise(i)
        if self._hover_item is not None:                    # no hover highlight while the page moves
            self.cv.delete(self._hover_item)
            self._hover_item = None
        self._layer_photo = photos

        def inside(i):
            c = self.cv.coords(i)
            return c and any(b[0] <= c[0] <= b[2] and b[1] <= c[1] <= b[3] for b in outer)
        skip = {self._img_item, still, *items}             # text, fields, knobs, previews… over a panel move with it
        moving = [i for i in self.cv.find_all() if i not in skip and inside(i)]
        for i in moving:
            self.cv.move(i, dx, dy)
        self._anim = {"t0": t0 if t0 is not None else time.perf_counter(), "dx": dx, "dy": dy, "at": (dx, dy),
                      "items": items, "moving": moving, "still": still, "img": img, "job": None, "mode": mode,
                      "dir": direction, "axis": axis}
        self._cp_anim_step()
        return True

    def _cp_anim_step(self):
        a = self._anim
        if a is None:
            return
        t = min(1.0, (time.perf_counter() - a["t0"]) * 1000 / SLIDE_MS)
        ease = 1 - (1 - t) ** 3
        at = (round(a["dx"] * (1 - ease)), round(a["dy"] * (1 - ease)))
        sx, sy = at[0] - a["at"][0], at[1] - a["at"][1]
        if sx or sy:
            for i in a["items"]:
                self.cv.move(i, sx, sy)
            for i in a["moving"]:
                self.cv.move(i, sx, sy)
            a["at"] = at
        if t >= 1.0:
            return self._cp_finish_anim()
        a["job"] = self.after(8, self._cp_anim_step)

    def _cp_finish_anim(self):
        a, self._anim = self._anim, None
        if a is None:
            return
        if a["job"]:
            try:
                self.after_cancel(a["job"])
            except tk.TclError:
                pass
        if any(a["at"]):
            for i in a["moving"]:
                self.cv.move(i, -a["at"][0], -a["at"][1])
        for i in a["items"] + [a["still"]]:
            self.cv.delete(i)
        self._layer_photo = None
        self._cp_show(a["img"])

    # ------------------------------------------------------------ slow work off the window's thread
    def in_background(self, key, work, done):
        """Run work() in a thread (Pillow only: no Tk there) and done(result) back in the window's thread, for a
        picture that can take seconds (the page shows without it meanwhile). One at a time per key; an error is
        printed and gives done(None)."""
        running = self.__dict__.setdefault("_bg_running", set())
        if key in running:
            return
        running.add(key)
        box: list = []

        def run():
            try:
                box.append(work())
            except Exception:
                import traceback
                traceback.print_exc()
                box.append(None)
        th = threading.Thread(target=run, daemon=True)
        th.start()

        def check():
            if th.is_alive():
                return self.after(40, check)
            running.discard(key)
            done(box[0] if box else None)
        self.after(40, check)

    # ------------------------------------------------------------ keyboard: Tab / Enter / Space over the hot spots
    def kb_allowed(self, key) -> bool:
        """May the keyboard reach this hot spot now? A page whose on_click refuses some clicks (busy, a job
        running…) answers the same here, so Tab / Enter / Space never do what the mouse would refuse."""
        return True

    def _kb_hits(self) -> list:
        """The hot spots Tab goes through, in reading order: keyed ones of a usable size, and only those above
        the last full-page blocker (an open sheet / picker makes the page under it unclickable)."""
        hits = [h for h in getattr(self, "hits", []) or [] if isinstance(h, tuple) and len(h) == 3
                and isinstance(h[0], (tuple, list)) and len(h[0]) == 4]
        try:
            W, H = self.cv.winfo_width() / self.k, self.cv.winfo_height() / self.k
        except tk.TclError:
            return []
        for i in range(len(hits) - 1, -1, -1):
            (x0, y0, x1, y1), _fn, key = hits[i]
            if key is None and x1 - x0 >= W * 0.9 and y1 - y0 >= H * 0.9:
                hits = hits[i + 1:]
                break
        out, seen = [], set()
        for box, fn, key in hits:
            x0, y0, x1, y1 = box
            if key is None or not callable(fn) or x1 - x0 < 4 or y1 - y0 < 4 or x1 <= 0 or y1 <= 0 \
                    or x0 >= W or y0 >= H:
                continue
            try:
                hash(key)
            except TypeError:
                continue
            if not self.kb_allowed(key):            # refused right now (busy…): not focusable either
                continue
            if key in seen:                         # drawn twice (a hover state…): the last one counts
                out = [h for h in out if h[2] != key]
            seen.add(key)
            out.append((box, fn, key))
        out.sort(key=lambda h: (round(h[0][1] / 12), h[0][0]))
        return out

    def _kb_handled(self, seq: str) -> bool:
        """True when the page binds seq itself (self.keys): that key stays the page's."""
        return any(k == seq for k, _fn in getattr(self, "keys", []) or [])

    def _kb_move(self, d: int):
        hits = self._kb_hits()
        if not hits:
            self._kb_set(None)
            return "break"
        keys = [h[2] for h in hits]
        if self._kb_key in keys:
            i = (keys.index(self._kb_key) + d) % len(keys)
        else:
            i = 0 if d > 0 else len(keys) - 1
        self._kb_set(keys[i])
        return "break"

    def _kb_press(self, seq: str):
        if self._kb_handled(seq):
            return None                             # the page's own binding (on the window) gets it
        hits = {h[2]: h for h in self._kb_hits()}
        key = self._kb_key if self._kb_key in hits else None
        if key is None and seq == "<Return>":
            key = self.primary_key if self.primary_key in hits else None
        if key is None or not self.kb_allowed(key):
            return None
        hits[key][1]()
        return "break"

    def _kb_set(self, key):
        self._kb_key = key
        self._kb_draw()

    def _kb_after_paint(self):
        """After a repaint: the ring follows its hot spot by key (gone: no ring). The canvas takes the keyboard
        when nothing else in the window has it, so Tab works without a click first."""
        if self._kb_key is not None and self._kb_key not in {h[2] for h in self._kb_hits()}:
            self._kb_key = None
        self._kb_draw()
        try:
            if self.cv.winfo_ismapped():
                f = self.cv.focus_get()
                if f is None or f is self.cv.winfo_toplevel():
                    self.cv.focus_set()
        except (tk.TclError, KeyError):
            pass

    def _kb_draw(self):
        cv = self.cv
        if self._kb_item is not None:
            cv.delete(self._kb_item)
            self._kb_item = None
        if self._kb_key is None:
            return
        box = next((h[0] for h in self._kb_hits() if h[2] == self._kb_key), None)
        if box is None:
            return
        k, pad = self.k, 3
        x0, y0, x1, y1 = box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad
        w, h = max(4, round((x1 - x0) * k)), max(4, round((y1 - y0) * k))
        r = min(w, h) // 2 if abs(w - h) <= 3 or h <= 50 * k else round(14 * k)
        self._kb_pic = ImageTk.PhotoImage(_rr_overlay(w, h, r, (0, 0, 0, 0), (255, 225, 74, 255)))
        self._kb_pic2 = ImageTk.PhotoImage(_rr_overlay(max(2, w - 2), max(2, h - 2), max(1, r - 1), (0, 0, 0, 0),
                                                       (255, 225, 74, 200)))
        # two rings 1 px apart: a 2 px yellow line (the app's call-to-action colour), on the canvas, never a repaint
        self._kb_item = "kbfocus"
        cv.create_image(round(x0 * k), round(y0 * k), image=self._kb_pic, anchor="nw", tags=("kbfocus",))
        cv.create_image(round(x0 * k) + 1, round(y0 * k) + 1, image=self._kb_pic2, anchor="nw",
                        tags=("kbfocus",))
        cv.tag_raise("kbfocus")


class AreaDrag:
    """An area drawn on a picture by dragging (self.drags, like a Slider): a canvas rectangle follows the mouse
    (no repaint while dragging); done(x0, y0, x1, y1) runs on release, or click(x, y) for a press without a drag.
    aspect (w / h) keeps the area's shape; bounds = the picture's box on the page."""

    def __init__(self, bounds, aspect, done, click=None):
        self.box, self.bounds, self.aspect, self.done, self.click = bounds, bounds, aspect, done, click
        self.p0 = self.p1 = None
        self.reset = None

    def _area(self):
        (ax, ay), (bx, by) = self.p0, self.p1
        w, h = abs(bx - ax), abs(by - ay)
        if self.aspect:
            w = max(w, h * self.aspect)
            h = w / self.aspect
        x0 = ax if bx >= ax else ax - w
        y0 = ay if by >= ay else ay - h
        return x0, y0, x0 + w, y0 + h

    def press_xy(self, page, x, y):
        self.p0 = self.p1 = (x, y)

    def drag_xy(self, page, x, y):
        self.p1 = (x, y)
        k = page.k
        x0, y0, x1, y1 = self._area()
        page.cv.delete("areadrag")
        page.cv.create_rectangle(x0 * k, y0 * k, x1 * k, y1 * k, outline="#ffd84a", width=max(2, round(2 * k)),
                                 dash=(6, 4), tags=("t", "areadrag"))

    def drag(self, page, x):                        # (Slider interface, unused)
        pass

    def release(self, page):
        page.cv.delete("areadrag")
        if self.p0 is None:
            return
        x0, y0, x1, y1 = self._area()
        if x1 - x0 < 8 and y1 - y0 < 8:
            if self.click:
                self.click(*self.p0)
        else:
            self.done(x0, y0, x1, y1)
        self.p0 = self.p1 = None


class ScrollDrag:
    """A drawn scroll bar, dragged (self.drags, like a Slider): hold the thumb and move it, or press the bar
    elsewhere to jump there. track = the bar's (x0, y0, x1, y1), thumb = the thumb's (y0, y1), max_scroll = the
    scroll at the bottom; set_scroll(value) runs while dragging and the page repaints live."""

    live_repaint = True
    reset = None

    def __init__(self, track, thumb, max_scroll, set_scroll, pad=8):
        x0, y0, x1, y1 = track
        self.box = (x0 - pad, y0, x1 + pad, y1)      # wider than the thin bar, to be easy to catch
        self.top, self.bottom, self.thumb = y0, y1, thumb
        self.max, self.set_scroll = max_scroll, set_scroll
        self.grab = None

    def add(self, page):
        page.drags.append((self.box, self))
        return self

    def press_xy(self, page, x, y):
        t0, t1 = self.thumb
        self.grab = y - t0 if t0 <= y <= t1 else (t1 - t0) / 2
        self.drag_xy(page, x, y)

    def drag_xy(self, page, x, y):
        t0, t1 = self.thumb
        room = (self.bottom - self.top) - (t1 - t0)
        if room <= 0 or self.grab is None:
            return
        f = min(1.0, max(0.0, (y - self.grab - self.top) / room))
        self.set_scroll(f * self.max)
        # not redraw_later(): it is pushed back by every mouse move, so a steady drag never repainted.
        # One repaint at a time, as soon as the last one is done; it uses the latest scroll.
        if not getattr(page, "_sd_job", None):
            def run():
                page._sd_job = None
                page.redraw()
            page._sd_job = page.after(1, run)

    def drag(self, page, x):                        # (Slider interface, unused)
        pass

    def release(self, page):
        self.grab = None


class Slider:
    """A value dragged along a bar. Drawn by Paint (the bar) + canvas items (the knob, the value) that move
    on their own while dragging; apply(value) runs once, on release."""

    def __init__(self, key, box, value, lo, hi, apply, live=None, step=1, reset=None):
        self.key, self.box, self.value = key, box, value
        self.lo, self.hi, self.apply, self.live, self.step, self.reset = lo, hi, apply, live, step, reset
        self.start = value

    def x_of(self, v) -> float:
        x0, _, x1, _ = self.box
        return x0 + (x1 - x0) * (v - self.lo) / (self.hi - self.lo)

    def value_at(self, x) -> float:
        x0, _, x1, _ = self.box
        v = self.lo + (self.hi - self.lo) * min(1.0, max(0.0, (x - x0) / (x1 - x0)))
        return round(v / self.step) * self.step

    def draw(self, page, p):
        """Knob + value as canvas items (tag knob:<key>), made when p is flushed."""
        k = page.k
        _, y0, _, y1 = self.box
        cy = (y0 + y1) / 2
        tag = f"knob:{self.key}"

        def op(cv):
            x = self.x_of(self.value) * k
            r = 8 * k
            cv.create_oval(x - r, cy * k - r, x + r, cy * k + r, fill="#ffffff", outline="#1c1838",
                           width=max(1, round(1.5 * k)), tags=("t", tag))
        p.ops.append(op)

    def drag(self, page, x):
        v = self.value_at(x)
        if v == self.value:
            return
        dx = (self.x_of(v) - self.x_of(self.value)) * page.k
        self.value = v
        page.cv.move(f"knob:{self.key}", dx, 0)
        if self.live:
            self.live(v)

    def release(self, page):
        if self.value != self.start:
            self.start = self.value
            self.apply(self.value)

    def set(self, page, v):
        """Jump to v (double-click: reset) and apply it."""
        self.drag(page, self.x_of(v))
        self.release(page)
