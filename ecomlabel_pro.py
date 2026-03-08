#!/usr/bin/env python3
"""
EcomLabel Pro — E-Commerce Label Crop & Generator
Windows Desktop App | CustomTkinter + PyMuPDF
"""

import customtkinter as ctk
from tkinter import filedialog, messagebox
import fitz  # PyMuPDF
import os
import threading
import io
from pathlib import Path

try:
    from reportlab.lib.units import inch, mm
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.graphics.barcode import code128
    HAS_RL = True
except ImportError:
    HAS_RL = False

# ──────────────────────────────────────────────
# Constants
# ──────────────────────────────────────────────
PT = 72  # PDF points per inch

PLATFORMS = {
    "meesho":   {"label": "Meesho",           "accent": "#e91e8c", "icon": "📦", "desc": "Upload Meesho shipping label PDFs. Auto-detects label content area, crops out blank margins, then resizes to your chosen output size — no quality loss."},
    "flipkart": {"label": "Flipkart",          "accent": "#2874F0", "icon": "🛒", "desc": "Upload Flipkart seller hub label PDFs. Labels are auto-cropped to content boundary and resized for direct thermal printing."},
    "amazon":   {"label": "Amazon",            "accent": "#FF9900", "icon": "📮", "desc": "Upload Amazon Seller Central shipping label PDFs. Tool auto-detects and crops the label region, resizes cleanly to output size."},
    "myntra":   {"label": "Myntra",            "accent": "#FF3F6C", "icon": "👗", "desc": "Upload Myntra shipping label PDFs. Labels are auto-cropped and perfectly resized, ready for printing."},
    "fba_box":  {"label": "Amazon FBA Box",    "accent": "#FF9900", "icon": "📫", "desc": "FBA box label PDFs have label on top and packing info on bottom. This tool splits each page at the midpoint — label goes to target size, info page is preserved."},
    "fbf_box":  {"label": "Flipkart FBF Box",  "accent": "#2874F0", "icon": "📬", "desc": "FBF box label PDFs contain label + packing slip on one page. Splits at configurable point, resizes label to output size, preserves info section."},
}

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

APP_BG     = "#0d1117"
SIDEBAR_BG = "#161b22"
CARD_BG    = "#1c2333"
BORDER     = "#30363d"
TEXT_DIM   = "#8b949e"


# ──────────────────────────────────────────────
# PDF Processing Engine
# ──────────────────────────────────────────────

def get_content_bbox(page: fitz.Page, padding: int = 10) -> fitz.Rect:
    """Detect bounding box of actual content on a PDF page (vector-level, no rasterizing)."""
    rects = []

    for block in page.get_text("blocks"):
        r = fitz.Rect(block[:4])
        if r.is_valid and r.get_area() > 1:
            rects.append(r)

    for img_info in page.get_images(full=True):
        for r in page.get_image_rects(img_info[0]):
            if r.is_valid and r.get_area() > 1:
                rects.append(r)

    for drawing in page.get_drawings():
        r = drawing.get("rect")
        if r and r.is_valid and r.get_area() > 1:
            rects.append(r)

    if not rects:
        return page.rect

    union = rects[0]
    for r in rects[1:]:
        union = union | r

    pw, ph = page.rect.width, page.rect.height
    return fitz.Rect(
        max(0, union.x0 - padding),
        max(0, union.y0 - padding),
        min(pw, union.x1 + padding),
        min(ph, union.y1 + padding),
    )


def process_label_crop(src_paths, out_dir, tw, th, progress_cb=None):
    """
    Crop labels to content bbox, then resize to (tw x th) in PDF points.
    show_pdf_page keeps content fully vector — zero quality loss on text/vectors.
    """
    results = []
    total = len(src_paths)

    for idx, src_path in enumerate(src_paths):
        try:
            src = fitz.open(src_path)
            out = fitz.open()

            for i in range(len(src)):
                page = src[i]
                bbox = get_content_bbox(page)
                np = out.new_page(width=tw, height=th)
                np.show_pdf_page(np.rect, src, i, clip=bbox)

            stem = Path(src_path).stem
            out_path = os.path.join(out_dir, f"{stem}_cropped.pdf")
            out.save(out_path, garbage=4, deflate=True)
            out.close()
            src.close()
            results.append(("ok", src_path, out_path))

        except Exception as e:
            results.append(("err", src_path, str(e)))

        if progress_cb:
            progress_cb(idx + 1, total)

    return results


def process_box_label_crop(src_paths, out_dir, tw, th, split_pct, progress_cb=None):
    """
    FBA/FBF: split each page at split_pct from top.
    Top = label → resized to (tw x th).
    Bottom = info → proportionally scaled to tw width.
    """
    results = []
    total = len(src_paths)

    for idx, src_path in enumerate(src_paths):
        try:
            src = fitz.open(src_path)
            out = fitz.open()

            for i in range(len(src)):
                page = src[i]
                pw, ph = page.rect.width, page.rect.height
                mid = ph * split_pct

                # ─ Label page (top) → target size
                lp = out.new_page(width=tw, height=th)
                lp.show_pdf_page(lp.rect, src, i, clip=fitz.Rect(0, 0, pw, mid))

                # ─ Info page (bottom) → proportionally scaled
                info_h = max(100.0, (ph - mid) * (tw / pw))
                ip = out.new_page(width=tw, height=info_h)
                ip.show_pdf_page(ip.rect, src, i, clip=fitz.Rect(0, mid, pw, ph))

            stem = Path(src_path).stem
            out_path = os.path.join(out_dir, f"{stem}_split.pdf")
            out.save(out_path, garbage=4, deflate=True)
            out.close()
            src.close()
            results.append(("ok", src_path, out_path))

        except Exception as e:
            results.append(("err", src_path, str(e)))

        if progress_cb:
            progress_cb(idx + 1, total)

    return results


def generate_fba_sticker_pdf(entries, out_path, tw, th):
    """Generate Amazon FBA barcode sticker PDF using ReportLab."""
    if not HAS_RL:
        raise ImportError("reportlab not installed. Run: pip install reportlab")

    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=(tw, th))

    for entry in entries:
        fnsku  = entry.get("fnsku", "UNKNOWN").strip()
        title  = entry.get("title", "")[:50]
        mrp    = entry.get("mrp", "")

        # Background
        c.setFillColorRGB(1, 1, 1)
        c.rect(0, 0, tw, th, fill=1, stroke=0)

        # Barcode
        try:
            bc = code128.Code128(fnsku, barWidth=1.1, barHeight=th * 0.38)
            bc_x = (tw - bc.width) / 2
            bc_y = th * 0.36
            bc.drawOn(c, bc_x, bc_y)
        except Exception:
            c.setFillColorRGB(0, 0, 0)
            c.setFont("Helvetica", 8)
            c.drawCentredString(tw / 2, th * 0.5, f"[{fnsku}]")

        # FNSKU text
        c.setFillColorRGB(0, 0, 0)
        c.setFont("Helvetica-Bold", 8)
        c.drawCentredString(tw / 2, th * 0.33, fnsku)

        # Title (wrap)
        c.setFont("Helvetica", 7)
        max_w = int(tw / 4.2)
        lines = [title[i:i+max_w] for i in range(0, len(title), max_w)][:3]
        y = th * 0.27
        for line in lines:
            c.drawCentredString(tw / 2, y, line)
            y -= 9

        # MRP
        if mrp:
            c.setFont("Helvetica-Bold", 9)
            c.setFillColorRGB(0.8, 0, 0)
            c.drawCentredString(tw / 2, 10, f"MRP: \u20b9{mrp}")

        # Border
        c.setStrokeColorRGB(0.8, 0.8, 0.8)
        c.setLineWidth(0.5)
        c.rect(1, 1, tw - 2, th - 2, fill=0, stroke=1)

        c.showPage()

    c.save()
    buf.seek(0)
    with open(out_path, "wb") as f:
        f.write(buf.read())


def generate_custom_label_pdf(entries, out_path, tw, th):
    """Generate custom label sticker PDF."""
    if not HAS_RL:
        raise ImportError("reportlab not installed. Run: pip install reportlab")

    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=(tw, th))

    for entry in entries:
        c.setFillColorRGB(1, 1, 1)
        c.rect(0, 0, tw, th, fill=1, stroke=0)

        barcode_val = entry.get("barcode", "").strip()
        has_bc = bool(barcode_val)
        text_area_h = th * 0.55 if has_bc else th - 10

        y = th - 14
        for key, val in entry.items():
            if key == "barcode":
                continue
            if y < (th * 0.48 if has_bc else 8):
                break
            c.setFillColorRGB(0.4, 0.4, 0.4)
            c.setFont("Helvetica", 6)
            c.drawString(8, y + 1, str(key).upper())
            c.setFillColorRGB(0, 0, 0)
            c.setFont("Helvetica-Bold", 9)
            c.drawString(8, y - 8, str(val)[:int(tw / 5.5)])
            y -= 22
            c.setStrokeColorRGB(0.9, 0.9, 0.9)
            c.setLineWidth(0.3)
            c.line(8, y + 4, tw - 8, y + 4)

        if has_bc:
            try:
                bc = code128.Code128(barcode_val, barWidth=1.0, barHeight=th * 0.22)
                bc_x = (tw - bc.width) / 2
                bc.drawOn(c, bc_x, 14)
                c.setFillColorRGB(0, 0, 0)
                c.setFont("Helvetica", 7)
                c.drawCentredString(tw / 2, 8, barcode_val)
            except Exception:
                pass

        c.setStrokeColorRGB(0.7, 0.7, 0.7)
        c.setLineWidth(0.5)
        c.rect(1, 1, tw - 2, th - 2, fill=0, stroke=1)
        c.showPage()

    c.save()
    buf.seek(0)
    with open(out_path, "wb") as f:
        f.write(buf.read())


# ──────────────────────────────────────────────
# UI Components
# ──────────────────────────────────────────────

class SidebarNavBtn(ctk.CTkButton):
    def __init__(self, master, icon, label, command, accent="#4a9eff", **kw):
        super().__init__(
            master,
            text=f"  {icon}  {label}",
            command=command,
            anchor="w",
            height=40,
            corner_radius=8,
            fg_color="transparent",
            hover_color="#ffffff12",
            text_color="#c9d1d9",
            font=ctk.CTkFont(size=13),
            **kw,
        )
        self._accent = accent

    def set_active(self, state: bool):
        if state:
            self.configure(
                fg_color=self._accent + "28",
                text_color="white",
                font=ctk.CTkFont(size=13, weight="bold"),
                border_width=1,
                border_color=self._accent + "66",
            )
        else:
            self.configure(
                fg_color="transparent",
                text_color="#c9d1d9",
                font=ctk.CTkFont(size=13),
                border_width=0,
            )


class DropZone(ctk.CTkFrame):
    """Click-to-browse PDF drop zone."""
    def __init__(self, master, on_select, **kw):
        super().__init__(
            master,
            corner_radius=12,
            border_width=2,
            border_color=BORDER,
            fg_color=CARD_BG,
            **kw,
        )
        self.on_select = on_select
        self.files = []

        self._icon = ctk.CTkLabel(self, text="📂", font=ctk.CTkFont(size=32))
        self._icon.pack(pady=(18, 2))
        self._msg = ctk.CTkLabel(
            self,
            text="Click to select PDF files",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="#c9d1d9",
        )
        self._msg.pack()
        self._sub = ctk.CTkLabel(
            self, text="Supports multiple files • Batch processing",
            font=ctk.CTkFont(size=11), text_color=TEXT_DIM,
        )
        self._sub.pack(pady=(2, 16))

        for w in [self, self._icon, self._msg, self._sub]:
            w.bind("<Button-1>", lambda e: self._browse())
            w.bind("<Enter>", lambda e: self.configure(border_color="#4a9eff66"))
            w.bind("<Leave>", lambda e: self.configure(border_color=BORDER))

    def _browse(self):
        paths = filedialog.askopenfilenames(
            title="Select PDF files",
            filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
        )
        if paths:
            self.files = list(paths)
            self._update(len(self.files))
            self.on_select(self.files)

    def _update(self, n):
        if n == 1:
            self._icon.configure(text="📄")
            self._msg.configure(text=Path(self.files[0]).name, text_color="white")
            self._sub.configure(text="1 file selected — click to change")
        else:
            self._icon.configure(text="📚")
            self._msg.configure(text=f"{n} files selected", text_color="white")
            self._sub.configure(text="Click to change selection")
        self.configure(border_color="#4a9eff88")

    def clear(self):
        self.files = []
        self._icon.configure(text="📂")
        self._msg.configure(text="Click to select PDF files", text_color="#c9d1d9")
        self._sub.configure(text="Supports multiple files • Batch processing")
        self.configure(border_color=BORDER)


class ProgressRow(ctk.CTkFrame):
    def __init__(self, master, **kw):
        super().__init__(master, fg_color="transparent", **kw)

        self.bar = ctk.CTkProgressBar(self, mode="determinate", height=8, corner_radius=4)
        self.bar.set(0)
        self.bar.pack(fill="x", pady=(0, 4))

        self.lbl = ctk.CTkLabel(self, text="Ready", font=ctk.CTkFont(size=11),
                                 text_color=TEXT_DIM)
        self.lbl.pack(anchor="w")

    def update(self, cur, total, msg=""):
        self.bar.set(cur / total if total else 0)
        self.lbl.configure(text=msg or f"Processing {cur} of {total}…", text_color=TEXT_DIM)

    def done(self, msg="Done!"):
        self.bar.set(1.0)
        self.lbl.configure(text="✅  " + msg, text_color="#4ade80")

    def error(self, msg):
        self.lbl.configure(text="❌  " + msg, text_color="#f87171")

    def reset(self):
        self.bar.set(0)
        self.lbl.configure(text="Ready", text_color=TEXT_DIM)


class OutFolderRow(ctk.CTkFrame):
    def __init__(self, master, default_dir=None, accent="#4a9eff", **kw):
        super().__init__(master, fg_color="transparent", **kw)
        default = default_dir or str(Path.home() / "Downloads")

        ctk.CTkLabel(self, text="Save to:", font=ctk.CTkFont(size=12),
                     text_color=TEXT_DIM).pack(side="left")
        self.var = ctk.StringVar(value=default)
        ctk.CTkEntry(self, textvariable=self.var, font=ctk.CTkFont(size=11),
                     fg_color=CARD_BG, border_color=BORDER).pack(
            side="left", fill="x", expand=True, padx=(8, 6))
        ctk.CTkButton(
            self, text="Browse", width=76, height=30, corner_radius=6,
            fg_color=accent + "55", hover_color=accent + "88",
            command=self._pick,
        ).pack(side="left")

    def _pick(self):
        d = filedialog.askdirectory(title="Select output folder")
        if d:
            self.var.set(d)

    def get(self):
        return self.var.get()


class LogBox(ctk.CTkTextbox):
    def __init__(self, master, **kw):
        super().__init__(master, font=ctk.CTkFont(size=11, family="Courier New"),
                         fg_color=CARD_BG, border_color=BORDER, border_width=1,
                         text_color="#c9d1d9", **kw)
        self._write("Log output will appear here…")
        self.configure(state="disabled")

    def _write(self, text):
        self.configure(state="normal")
        self.delete("1.0", "end")
        self.insert("end", text)
        self.configure(state="disabled")

    def show(self, lines: list[str]):
        self._write("\n".join(lines))


# ──────────────────────────────────────────────
# Pages
# ──────────────────────────────────────────────

class LabelCropPage(ctk.CTkFrame):
    def __init__(self, master, platform_key, app, **kw):
        super().__init__(master, fg_color="transparent", **kw)
        self.pkey = platform_key
        self.app  = app
        info = PLATFORMS[platform_key]
        self.accent = info["accent"]
        self._build(info)

    def _build(self, info):
        # Header card
        header = ctk.CTkFrame(self, corner_radius=12, fg_color=CARD_BG,
                              border_width=1, border_color=self.accent + "44")
        header.pack(fill="x", padx=20, pady=(10, 6))

        ctk.CTkLabel(header, text=f"{info['icon']}  {info['label']} Label Crop",
                     font=ctk.CTkFont(size=16, weight="bold"),
                     text_color=self.accent).pack(anchor="w", padx=16, pady=(12, 4))
        ctk.CTkLabel(header, text=info["desc"],
                     font=ctk.CTkFont(size=12), text_color=TEXT_DIM,
                     wraplength=580, justify="left").pack(anchor="w", padx=16, pady=(0, 12))

        # Drop zone
        self.drop = DropZone(self, self._on_files, height=110)
        self.drop.pack(fill="x", padx=20, pady=6)

        # Output folder
        self.out_row = OutFolderRow(self, accent=self.accent)
        self.out_row.pack(fill="x", padx=20, pady=6)

        # Process button
        self.btn = ctk.CTkButton(
            self, text=f"  ✂️   Crop & Resize Labels",
            height=48, corner_radius=10,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color=self.accent, hover_color=self.accent,
            command=self._run,
        )
        self.btn.pack(fill="x", padx=20, pady=10)

        # Progress + log
        self.prog = ProgressRow(self)
        self.prog.pack(fill="x", padx=20, pady=(0, 6))

        self.log = LogBox(self, height=110)
        self.log.pack(fill="x", padx=20, pady=(0, 20))

    def _on_files(self, files):
        self.log.show([f"Selected {len(files)} file(s):"] +
                      [f"  • {Path(f).name}" for f in files])

    def _run(self):
        if not self.drop.files:
            messagebox.showwarning("No files", "Please select PDF files first.")
            return
        out_dir = self.out_row.get()
        if not os.path.isdir(out_dir):
            messagebox.showerror("Bad folder", "Output folder does not exist.")
            return

        tw, th = self.app.get_target_size()
        if tw is None:
            return

        self.btn.configure(state="disabled", text="⏳  Processing…")
        self.prog.reset()
        files = self.drop.files[:]

        def work():
            def cb(c, t):
                self.after(0, lambda: self.prog.update(c, t))

            results = process_label_crop(files, out_dir, tw, th, cb)
            ok  = [r for r in results if r[0] == "ok"]
            err = [r for r in results if r[0] == "err"]
            lines = [f"✅ {Path(r[1]).name}  →  {Path(r[2]).name}" for r in ok]
            lines += [f"❌ {Path(r[1]).name}: {r[2]}" for r in err]
            msg = f"{len(ok)} processed" + (f", {len(err)} errors" if err else " — all OK!")
            self.after(0, lambda: self.prog.done(msg))
            self.after(0, lambda: self.log.show(lines))
            self.after(0, lambda: self.btn.configure(
                state="normal", text="  ✂️   Crop & Resize Labels"))

        threading.Thread(target=work, daemon=True).start()


class BoxLabelCropPage(ctk.CTkFrame):
    def __init__(self, master, platform_key, app, **kw):
        super().__init__(master, fg_color="transparent", **kw)
        self.pkey   = platform_key
        self.app    = app
        info        = PLATFORMS[platform_key]
        self.accent = info["accent"]
        self._build(info)

    def _build(self, info):
        header = ctk.CTkFrame(self, corner_radius=12, fg_color=CARD_BG,
                              border_width=1, border_color=self.accent + "44")
        header.pack(fill="x", padx=20, pady=(10, 6))
        ctk.CTkLabel(header, text=f"{info['icon']}  {info['label']} Label Crop",
                     font=ctk.CTkFont(size=16, weight="bold"),
                     text_color=self.accent).pack(anchor="w", padx=16, pady=(12, 4))
        ctk.CTkLabel(header, text=info["desc"],
                     font=ctk.CTkFont(size=12), text_color=TEXT_DIM,
                     wraplength=580, justify="left").pack(anchor="w", padx=16, pady=(0, 12))

        # Split config
        cfg = ctk.CTkFrame(self, corner_radius=10, fg_color=CARD_BG,
                           border_width=1, border_color=BORDER)
        cfg.pack(fill="x", padx=20, pady=6)

        ctk.CTkLabel(cfg, text="⚙️  Split Configuration",
                     font=ctk.CTkFont(size=12, weight="bold"),
                     text_color="#c9d1d9").pack(anchor="w", padx=14, pady=(10, 6))

        row = ctk.CTkFrame(cfg, fg_color="transparent")
        row.pack(anchor="w", padx=14, pady=(0, 10))

        ctk.CTkLabel(row, text="Label area (top):", font=ctk.CTkFont(size=12),
                     text_color=TEXT_DIM).pack(side="left")
        self.split_var = ctk.StringVar(value="50%")
        ctk.CTkComboBox(row, values=["40%", "45%", "50%", "55%", "60%"],
                        variable=self.split_var, width=85, command=lambda v: None).pack(
            side="left", padx=8)
        ctk.CTkLabel(row, text="of page height is treated as the shipping label",
                     font=ctk.CTkFont(size=11), text_color=TEXT_DIM).pack(side="left")

        self.drop = DropZone(self, self._on_files, height=110)
        self.drop.pack(fill="x", padx=20, pady=6)

        self.out_row = OutFolderRow(self, accent=self.accent)
        self.out_row.pack(fill="x", padx=20, pady=6)

        self.btn = ctk.CTkButton(
            self, text="  ✂️   Split & Resize Box Labels",
            height=48, corner_radius=10,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color=self.accent, hover_color=self.accent,
            command=self._run,
        )
        self.btn.pack(fill="x", padx=20, pady=10)

        self.prog = ProgressRow(self)
        self.prog.pack(fill="x", padx=20, pady=(0, 6))

        self.log = LogBox(self, height=110)
        self.log.pack(fill="x", padx=20, pady=(0, 20))

    def _on_files(self, files):
        self.log.show([f"Selected {len(files)} file(s):"] +
                      [f"  • {Path(f).name}" for f in files])

    def _run(self):
        if not self.drop.files:
            messagebox.showwarning("No files", "Please select PDF files first.")
            return
        out_dir = self.out_row.get()
        if not os.path.isdir(out_dir):
            messagebox.showerror("Bad folder", "Output folder does not exist.")
            return

        tw, th = self.app.get_target_size()
        if tw is None:
            return

        split_pct = int(self.split_var.get().replace("%", "")) / 100.0
        files = self.drop.files[:]
        self.btn.configure(state="disabled", text="⏳  Processing…")
        self.prog.reset()

        def work():
            def cb(c, t):
                self.after(0, lambda: self.prog.update(c, t))

            results = process_box_label_crop(files, out_dir, tw, th, split_pct, cb)
            ok  = [r for r in results if r[0] == "ok"]
            err = [r for r in results if r[0] == "err"]
            lines = [f"✅ {Path(r[1]).name}  →  {Path(r[2]).name}" for r in ok]
            lines += [f"❌ {Path(r[1]).name}: {r[2]}" for r in err]
            msg = f"{len(ok)} processed" + (f", {len(err)} errors" if err else " — all OK!")
            self.after(0, lambda: self.prog.done(msg))
            self.after(0, lambda: self.log.show(lines))
            self.after(0, lambda: self.btn.configure(
                state="normal", text="  ✂️   Split & Resize Box Labels"))

        threading.Thread(target=work, daemon=True).start()


class GenerateStickerPage(ctk.CTkFrame):
    def __init__(self, master, mode: str, app, **kw):
        super().__init__(master, fg_color="transparent", **kw)
        self.mode   = mode
        self.app    = app
        self.accent = "#FF9900" if mode == "fba" else "#7c3aed"
        self.queue: list[dict] = []
        self._build()

    def _build(self):
        if not HAS_RL:
            ctk.CTkLabel(
                self,
                text="⚠️  reportlab not installed\n\nRun:  pip install reportlab",
                font=ctk.CTkFont(size=15), text_color="#f87171",
            ).pack(expand=True)
            return

        is_fba = self.mode == "fba"
        title  = "Generate Amazon FBA Sticker" if is_fba else "Generate Custom Label Sticker"
        icon   = "🏷️" if is_fba else "🔖"

        # Header
        header = ctk.CTkFrame(self, corner_radius=12, fg_color=CARD_BG,
                              border_width=1, border_color=self.accent + "44")
        header.pack(fill="x", padx=20, pady=(10, 6))
        ctk.CTkLabel(header, text=f"{icon}  {title}",
                     font=ctk.CTkFont(size=16, weight="bold"),
                     text_color=self.accent).pack(anchor="w", padx=16, pady=(12, 4))
        desc = ("Enter FNSKU / barcode, product title, and MRP. Each entry generates one label page at your selected output size."
                if is_fba else
                "Add custom field entries. Optionally include a barcode value. Each entry becomes one label page.")
        ctk.CTkLabel(header, text=desc,
                     font=ctk.CTkFont(size=12), text_color=TEXT_DIM,
                     wraplength=580, justify="left").pack(anchor="w", padx=16, pady=(0, 12))

        # Input form
        form = ctk.CTkFrame(self, corner_radius=12, fg_color=CARD_BG,
                            border_width=1, border_color=BORDER)
        form.pack(fill="x", padx=20, pady=6)
        ctk.CTkLabel(form, text="Add Label Entry",
                     font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=14, pady=(12, 6))

        fields_row = ctk.CTkFrame(form, fg_color="transparent")
        fields_row.pack(fill="x", padx=14, pady=(0, 8))

        self.field_widgets: dict[str, ctk.CTkEntry] = {}
        if is_fba:
            field_defs = [
                ("FNSKU",         "e.g. X001ABCDEF",   180),
                ("Product Title", "Product name",       240),
                ("MRP (₹)",       "e.g. 499",           90),
                ("Quantity",      "1",                  70),
            ]
        else:
            field_defs = [
                ("Label Text",    "Main text on label", 220),
                ("Sub Text",      "Secondary info",     180),
                ("Barcode",       "Optional barcode",   180),
                ("Quantity",      "1",                  70),
            ]

        for col, (label, ph, w) in enumerate(field_defs):
            cell = ctk.CTkFrame(fields_row, fg_color="transparent")
            cell.grid(row=0, column=col, padx=5, sticky="w")
            ctk.CTkLabel(cell, text=label, font=ctk.CTkFont(size=10),
                         text_color=TEXT_DIM).pack(anchor="w")
            e = ctk.CTkEntry(cell, placeholder_text=ph, width=w,
                             fg_color="#0d1117", border_color=BORDER)
            e.pack()
            self.field_widgets[label] = e

        btns = ctk.CTkFrame(form, fg_color="transparent")
        btns.pack(anchor="w", padx=14, pady=(4, 12))
        ctk.CTkButton(btns, text="+ Add to Queue", width=130, height=32, corner_radius=6,
                      fg_color=self.accent, command=self._add).pack(side="left")
        ctk.CTkButton(btns, text="🗑 Clear Queue", width=110, height=32, corner_radius=6,
                      fg_color="#374151", hover_color="#4b5563",
                      command=self._clear).pack(side="left", padx=8)

        # Queue status
        self.queue_lbl = ctk.CTkLabel(
            self, text="Queue is empty — add entries above",
            font=ctk.CTkFont(size=12), text_color=TEXT_DIM,
        )
        self.queue_lbl.pack(anchor="w", padx=20, pady=(6, 0))

        # Output file
        out_row = ctk.CTkFrame(self, fg_color="transparent")
        out_row.pack(fill="x", padx=20, pady=8)
        ctk.CTkLabel(out_row, text="Save as:", font=ctk.CTkFont(size=12),
                     text_color=TEXT_DIM).pack(side="left")
        default_name = "fba_stickers.pdf" if is_fba else "custom_labels.pdf"
        self.out_var = ctk.StringVar(
            value=str(Path.home() / "Downloads" / default_name))
        ctk.CTkEntry(out_row, textvariable=self.out_var, font=ctk.CTkFont(size=11),
                     fg_color=CARD_BG, border_color=BORDER).pack(
            side="left", fill="x", expand=True, padx=(8, 6))
        ctk.CTkButton(out_row, text="Browse", width=76, height=30, corner_radius=6,
                      fg_color=self.accent + "55", hover_color=self.accent + "88",
                      command=self._pick_out).pack(side="left")

        # Generate button
        self.gen_btn = ctk.CTkButton(
            self, text=f"  {icon}   {title}",
            height=48, corner_radius=10,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color=self.accent, command=self._generate,
        )
        self.gen_btn.pack(fill="x", padx=20, pady=10)

        self.status_lbl = ctk.CTkLabel(self, text="", font=ctk.CTkFont(size=12))
        self.status_lbl.pack(pady=4)

    def _add(self):
        vals = {k: w.get().strip() for k, w in self.field_widgets.items()}
        qty  = max(1, int(vals.pop("Quantity", None) or "1"))
        entry = {k: v for k, v in vals.items() if v}

        if not any(entry.values()):
            messagebox.showwarning("Empty", "Fill in at least one field.")
            return

        for _ in range(qty):
            self.queue.append(entry.copy())

        for w in self.field_widgets.values():
            w.delete(0, "end")

        n = len(self.queue)
        self.queue_lbl.configure(
            text=f"✅  {n} label(s) in queue (×{qty} added just now)",
            text_color="#4ade80",
        )

    def _clear(self):
        self.queue = []
        self.queue_lbl.configure(
            text="Queue is empty — add entries above", text_color=TEXT_DIM)

    def _pick_out(self):
        p = filedialog.asksaveasfilename(
            title="Save label PDF as",
            defaultextension=".pdf",
            filetypes=[("PDF files", "*.pdf")],
        )
        if p:
            self.out_var.set(p)

    def _generate(self):
        if not self.queue:
            messagebox.showwarning("Empty queue", "Add at least one label entry first.")
            return

        tw, th = self.app.get_target_size()
        if tw is None:
            return

        out_path = self.out_var.get()
        try:
            if self.mode == "fba":
                mapped = [{"fnsku": e.get("FNSKU", ""),
                           "title": e.get("Product Title", ""),
                           "mrp":   e.get("MRP (₹)", "")} for e in self.queue]
                generate_fba_sticker_pdf(mapped, out_path, tw, th)
            else:
                mapped = [{"Label Text": e.get("Label Text", ""),
                           "Sub Text":   e.get("Sub Text", ""),
                           "barcode":    e.get("Barcode", "")} for e in self.queue]
                generate_custom_label_pdf(mapped, out_path, tw, th)

            self.status_lbl.configure(
                text=f"✅  Saved {len(self.queue)} labels → {Path(out_path).name}",
                text_color="#4ade80",
            )
        except Exception as ex:
            messagebox.showerror("Error", str(ex))
            self.status_lbl.configure(text=f"❌  {ex}", text_color="#f87171")


class DashboardPage(ctk.CTkFrame):
    def __init__(self, master, app, **kw):
        super().__init__(master, fg_color="transparent", **kw)
        self.app = app
        self._build()

    def _build(self):
        # Hero
        hero = ctk.CTkFrame(self, corner_radius=16, fg_color="#161f2e",
                            border_width=1, border_color="#1e3a5f")
        hero.pack(fill="x", padx=20, pady=(16, 10))

        ctk.CTkLabel(hero, text="EcomLabel Pro  🏷️",
                     font=ctk.CTkFont(size=26, weight="bold"),
                     text_color="white").pack(anchor="w", padx=24, pady=(20, 4))
        ctk.CTkLabel(
            hero,
            text="Crop, resize, and generate e-commerce shipping labels — fully offline, zero quality loss.",
            font=ctk.CTkFont(size=13), text_color=TEXT_DIM, justify="left",
        ).pack(anchor="w", padx=24, pady=(0, 20))

        # Tool cards grid
        ctk.CTkLabel(self, text="Quick Access", font=ctk.CTkFont(size=14, weight="bold"),
                     text_color="#c9d1d9").pack(anchor="w", padx=20, pady=(6, 6))

        grid = ctk.CTkFrame(self, fg_color="transparent")
        grid.pack(fill="x", padx=20)
        for i in range(4):
            grid.columnconfigure(i, weight=1)

        cards = [
            ("📦", "Meesho",         "Auto-crop labels",        "#e91e8c", "meesho"),
            ("🛒", "Flipkart",       "Auto-crop labels",        "#2874F0", "flipkart"),
            ("📮", "Amazon",         "Auto-crop labels",        "#FF9900", "amazon"),
            ("👗", "Myntra",         "Auto-crop labels",        "#FF3F6C", "myntra"),
            ("📫", "Amazon FBA Box", "Split + resize",          "#FF9900", "fba_box"),
            ("📬", "Flipkart FBF",   "Split + resize",          "#2874F0", "fbf_box"),
            ("🏷️", "FBA Sticker",    "Generate barcodes",       "#16a34a", "gen_fba"),
            ("🔖", "Custom Label",   "Generate custom labels",  "#7c3aed", "gen_label"),
        ]

        for i, (icon, title, sub, color, key) in enumerate(cards):
            card = ctk.CTkFrame(grid, corner_radius=12, fg_color=CARD_BG,
                                border_width=1, border_color=color + "44")
            card.grid(row=i // 4, column=i % 4, padx=6, pady=6, sticky="nsew")

            ctk.CTkLabel(card, text=icon, font=ctk.CTkFont(size=28)).pack(pady=(14, 2))
            ctk.CTkLabel(card, text=title, font=ctk.CTkFont(size=12, weight="bold"),
                         text_color=color).pack()
            ctk.CTkLabel(card, text=sub, font=ctk.CTkFont(size=10),
                         text_color=TEXT_DIM).pack(pady=(2, 8))
            k = key
            ctk.CTkButton(
                card, text="Open →", height=28, corner_radius=6, width=80,
                font=ctk.CTkFont(size=11),
                fg_color=color + "44", hover_color=color + "77", text_color="white",
                command=lambda k=k: self.app.navigate(k),
            ).pack(pady=(0, 14))

        # Info strip
        info = ctk.CTkFrame(self, corner_radius=10, fg_color="#0d2137",
                            border_width=1, border_color="#1e3a5f")
        info.pack(fill="x", padx=20, pady=(12, 20))
        ctk.CTkLabel(
            info,
            text="💡  All PDF operations are vector-level — text, lines, and graphics stay crisp at any size.  "
                 "Use the Output Size selector in the top bar to control label dimensions globally.",
            font=ctk.CTkFont(size=11), text_color="#6ca6d4", wraplength=640, justify="left",
        ).pack(padx=16, pady=10)


# ──────────────────────────────────────────────
# Main App Window
# ──────────────────────────────────────────────

TOOL_META = {
    "dashboard": {"title": "Dashboard",                  "accent": "#4a9eff"},
    "meesho":    {"title": "📦  Meesho Label Crop",       "accent": "#e91e8c"},
    "flipkart":  {"title": "🛒  Flipkart Label Crop",     "accent": "#2874F0"},
    "amazon":    {"title": "📮  Amazon Label Crop",       "accent": "#FF9900"},
    "myntra":    {"title": "👗  Myntra Label Crop",       "accent": "#FF3F6C"},
    "fba_box":   {"title": "📫  Amazon FBA Box Crop",     "accent": "#FF9900"},
    "fbf_box":   {"title": "📬  Flipkart FBF Box Crop",   "accent": "#2874F0"},
    "gen_fba":   {"title": "🏷️  Generate FBA Sticker",   "accent": "#16a34a"},
    "gen_label": {"title": "🔖  Generate Custom Label",  "accent": "#7c3aed"},
}


class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("EcomLabel Pro")
        self.geometry("1060x700")
        self.minsize(920, 620)
        self.configure(fg_color=APP_BG)

        self._nav_btns: dict[str, SidebarNavBtn] = {}
        self._pages:    dict[str, ctk.CTkFrame]  = {}
        self._current   = None

        self._build_layout()
        self._build_pages()
        self.navigate("dashboard")

    # ── Size helper ────────────────────────────────────────────────
    def get_target_size(self):
        """Return (width_pts, height_pts) for the selected output size."""
        sel = self.size_var.get()
        if sel == "4×6 inch (Thermal)":
            return (4 * PT, 6 * PT)
        if sel == "6×4 inch (Landscape)":
            return (6 * PT, 4 * PT)
        # Custom
        try:
            w = float(self.cw_var.get())
            h = float(self.ch_var.get())
            unit = self.unit_var.get()
            if unit == "inch":
                return (w * PT, h * PT)
            if unit == "mm":
                return (w * PT / 25.4, h * PT / 25.4)
            if unit == "cm":
                return (w * PT / 2.54, h * PT / 2.54)
        except ValueError:
            messagebox.showerror("Invalid size",
                                 "Please enter valid numbers for custom width / height.")
            return (None, None)
        return (4 * PT, 6 * PT)

    # ── Layout ─────────────────────────────────────────────────────
    def _build_layout(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # ── Sidebar ───────────────────────────────────────────────
        sb = ctk.CTkFrame(self, width=215, corner_radius=0,
                          fg_color=SIDEBAR_BG)
        sb.grid(row=0, column=0, sticky="nsew")
        sb.grid_propagate(False)

        # Logo
        logo_f = ctk.CTkFrame(sb, fg_color="transparent")
        logo_f.pack(fill="x", padx=14, pady=(18, 10))
        ctk.CTkLabel(logo_f, text="EcomLabel",
                     font=ctk.CTkFont(size=20, weight="bold"),
                     text_color="#4a9eff").pack(anchor="w")
        ctk.CTkLabel(logo_f, text="Pro  ·  Label Tool",
                     font=ctk.CTkFont(size=10), text_color="#4a6a8a").pack(anchor="w")

        ctk.CTkFrame(sb, height=1, fg_color=BORDER).pack(fill="x", padx=10, pady=6)

        # Nav sections
        nav_sections = [
            ("", [
                ("🏠", "Dashboard", "dashboard", "#4a9eff"),
            ]),
            ("LABEL CROP", [
                ("📦", "Meesho",   "meesho",   "#e91e8c"),
                ("🛒", "Flipkart", "flipkart", "#2874F0"),
                ("📮", "Amazon",   "amazon",   "#FF9900"),
                ("👗", "Myntra",   "myntra",   "#FF3F6C"),
            ]),
            ("ADVANCED", [
                ("📫", "Amazon FBA Box",    "fba_box",  "#FF9900"),
                ("📬", "Flipkart FBF Box",  "fbf_box",  "#2874F0"),
            ]),
            ("GENERATE", [
                ("🏷️", "FBA Sticker",    "gen_fba",   "#16a34a"),
                ("🔖", "Custom Label",   "gen_label", "#7c3aed"),
            ]),
        ]

        for section_title, items in nav_sections:
            if section_title:
                ctk.CTkLabel(sb, text=section_title,
                             font=ctk.CTkFont(size=9, weight="bold"),
                             text_color="#4a6a8a").pack(
                    anchor="w", padx=16, pady=(10, 2))
            for icon, label, key, accent in items:
                btn = SidebarNavBtn(sb, icon, label,
                                    command=lambda k=key: self.navigate(k),
                                    accent=accent)
                btn.pack(fill="x", padx=8, pady=1)
                self._nav_btns[key] = btn

        ctk.CTkFrame(sb, height=1, fg_color=BORDER).pack(fill="x", padx=10, pady=8)
        ctk.CTkLabel(sb, text="v1.0  •  Fully Offline",
                     font=ctk.CTkFont(size=9), text_color="#3a5a7a").pack(
            side="bottom", pady=10)

        # ── Right panel ───────────────────────────────────────────
        right = ctk.CTkFrame(self, corner_radius=0, fg_color=APP_BG)
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_rowconfigure(1, weight=1)
        right.grid_columnconfigure(0, weight=1)

        # Top bar
        topbar = ctk.CTkFrame(right, height=54, corner_radius=0,
                              fg_color=SIDEBAR_BG, border_width=0)
        topbar.grid(row=0, column=0, sticky="ew")
        topbar.grid_propagate(False)
        topbar.grid_columnconfigure(0, weight=1)

        self.page_title_lbl = ctk.CTkLabel(
            topbar, text="Dashboard",
            font=ctk.CTkFont(size=15, weight="bold"), text_color="white",
        )
        self.page_title_lbl.grid(row=0, column=0, padx=20, sticky="w")

        # Size selector (right side of topbar)
        size_f = ctk.CTkFrame(topbar, fg_color="transparent")
        size_f.grid(row=0, column=1, padx=16, sticky="e")

        ctk.CTkLabel(size_f, text="Output Size:",
                     font=ctk.CTkFont(size=11),
                     text_color=TEXT_DIM).pack(side="left", padx=(0, 6))

        self.size_var = ctk.StringVar(value="4×6 inch (Thermal)")
        size_cb = ctk.CTkComboBox(
            size_f,
            values=["4×6 inch (Thermal)", "6×4 inch (Landscape)", "Custom"],
            variable=self.size_var, width=170,
            font=ctk.CTkFont(size=11),
            command=self._on_size_select,
        )
        size_cb.pack(side="left")

        # Custom size inputs (hidden initially)
        self.custom_f = ctk.CTkFrame(size_f, fg_color="transparent")
        ctk.CTkLabel(self.custom_f, text="W:", font=ctk.CTkFont(size=11),
                     text_color=TEXT_DIM).pack(side="left")
        self.cw_var = ctk.StringVar(value="4")
        ctk.CTkEntry(self.custom_f, textvariable=self.cw_var, width=46,
                     font=ctk.CTkFont(size=11),
                     fg_color=CARD_BG, border_color=BORDER).pack(side="left", padx=3)
        ctk.CTkLabel(self.custom_f, text="H:", font=ctk.CTkFont(size=11),
                     text_color=TEXT_DIM).pack(side="left", padx=(4, 0))
        self.ch_var = ctk.StringVar(value="6")
        ctk.CTkEntry(self.custom_f, textvariable=self.ch_var, width=46,
                     font=ctk.CTkFont(size=11),
                     fg_color=CARD_BG, border_color=BORDER).pack(side="left", padx=3)
        self.unit_var = ctk.StringVar(value="inch")
        ctk.CTkComboBox(self.custom_f,
                        values=["inch", "mm", "cm"],
                        variable=self.unit_var, width=70,
                        font=ctk.CTkFont(size=11)).pack(side="left", padx=3)

        # Content area
        self.content = ctk.CTkScrollableFrame(
            right, corner_radius=0, fg_color=APP_BG)
        self.content.grid(row=1, column=0, sticky="nsew")
        self.content.grid_columnconfigure(0, weight=1)

    def _on_size_select(self, val):
        if val == "Custom":
            self.custom_f.pack(side="left", padx=(10, 0))
        else:
            self.custom_f.pack_forget()

    # ── Pages ──────────────────────────────────────────────────────
    def _build_pages(self):
        self._pages["dashboard"] = DashboardPage(self.content, self)
        for key in ["meesho", "flipkart", "amazon", "myntra"]:
            self._pages[key] = LabelCropPage(self.content, key, self)
        for key in ["fba_box", "fbf_box"]:
            self._pages[key] = BoxLabelCropPage(self.content, key, self)
        self._pages["gen_fba"]   = GenerateStickerPage(self.content, "fba", self)
        self._pages["gen_label"] = GenerateStickerPage(self.content, "custom", self)

        for page in self._pages.values():
            page.grid(row=0, column=0, sticky="nsew")

    # ── Navigation ─────────────────────────────────────────────────
    def navigate(self, key: str):
        if self._current and self._current in self._nav_btns:
            self._nav_btns[self._current].set_active(False)
        if key in self._nav_btns:
            self._nav_btns[key].set_active(True)
        self._current = key

        if key in self._pages:
            self._pages[key].tkraise()

        meta = TOOL_META.get(key, {})
        self.page_title_lbl.configure(text=meta.get("title", key))


if __name__ == "__main__":
    app = App()
    app.mainloop()
