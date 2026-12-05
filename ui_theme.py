from tkinter import ttk


APP_BACKGROUND = "#F3F5F9"
CARD_BACKGROUND = "#FFFFFF"
TEXT_COLOR = "#172B4D"
MUTED_COLOR = "#64748B"
ACCENT_COLOR = "#2563EB"


def apply_app_theme(root):
    style = ttk.Style(root)
    if "vista" in style.theme_names():
        style.theme_use("vista")

    style.configure("App.TFrame", background=APP_BACKGROUND)
    style.configure("Card.TFrame", background=CARD_BACKGROUND)
    style.configure("Title.TLabel", background=APP_BACKGROUND,
                    foreground=TEXT_COLOR, font=("Segoe UI", 18, "bold"))
    style.configure("Subtitle.TLabel", background=APP_BACKGROUND,
                    foreground=MUTED_COLOR, font=("Segoe UI", 9))
    style.configure("CardHeading.TLabel", background=CARD_BACKGROUND,
                    foreground=TEXT_COLOR, font=("Segoe UI", 11, "bold"))
    style.configure("Metric.TLabel", background=CARD_BACKGROUND,
                    foreground=ACCENT_COLOR, font=("Segoe UI", 9, "bold"))
    style.configure("Muted.TLabel", foreground=MUTED_COLOR)
    style.configure("Section.TLabel", background=CARD_BACKGROUND,
                    foreground=TEXT_COLOR, font=("Segoe UI", 10, "bold"))
    style.configure("Card.TLabelframe", background=CARD_BACKGROUND,
                    bordercolor="#DCE3EE", relief="solid")
    style.configure("Card.TLabelframe.Label", background=CARD_BACKGROUND,
                    foreground=TEXT_COLOR, font=("Segoe UI", 10, "bold"))
    style.configure("TNotebook", background=APP_BACKGROUND, borderwidth=0)
    style.configure("TNotebook.Tab", padding=(16, 9),
                    font=("Segoe UI", 10, "bold"))
    style.configure("Primary.TButton", padding=(12, 8),
                    font=("Segoe UI", 10, "bold"))
    style.map("Primary.TButton",
              foreground=[("disabled", MUTED_COLOR)],
              background=[("!disabled", ACCENT_COLOR)])
    style.configure("Treeview", rowheight=30, font=("Segoe UI", 10),
                    background=CARD_BACKGROUND,
                    fieldbackground=CARD_BACKGROUND, foreground=TEXT_COLOR)
    style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"),
                    foreground=TEXT_COLOR)
