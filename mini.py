"""Small, independent always-on-top selector for the running Echo service."""

import ctypes as c
import tkinter as tk


def raw_entry(entry):
    # Only the Echo TIP in our own Tk toplevel reads this property.
    u = c.windll.user32
    u.GetAncestor.restype = c.c_void_p
    hwnd = c.c_void_p(u.GetAncestor(c.c_void_p(entry.winfo_id()), 2))
    if hwnd.value:
        entry.bind("<FocusIn>", lambda e: u.SetPropW(hwnd, "EchoRawPinyin", 1), add="+")
        entry.bind(
            "<FocusOut>", lambda e: u.RemovePropW(hwnd, "EchoRawPinyin"), add="+"
        )


class Mini:
    def __init__(self, app, parent):
        self.app = app
        self.enabled = tk.BooleanVar(
            value=app.cfg.get("mini", "1") == "1" and bool(app.host)
        )
        tk.Checkbutton(
            parent,
            text="置顶浮窗",
            bg=parent["bg"],
            activebackground=parent["bg"],
            fg="#195dcc",
            cursor="hand2",
            font=("Microsoft YaHei UI", -14),
            variable=self.enabled,
            command=self.toggle,
        ).pack(anchor="w", pady=(0, 9), before=app.status)
        w = self.w = tk.Toplevel(app.r)
        w.withdraw()
        w.title("Echo · 快速切换")
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg="#c6c3e3", padx=1, pady=1)
        body = tk.Frame(w, bg="white")
        body.pack(fill="x")
        logo = self.logo = tk.Canvas(
            body,
            bg="#574aba",
            width=35,
            height=36,
            highlightthickness=0,
            cursor="fleur",
        )
        logo.pack(side="left")
        for x, h in [(8, 3), (14, 7), (20, 10), (26, 4)]:
            logo.create_line(
                x, 18 - h, x, 18 + h, fill="white", width=3, capstyle="round"
            )
        logo.bind("<Button-1>", self.start)
        logo.bind("<B1-Motion>", self.move)
        logo.bind("<ButtonRelease-1>", self.release)
        self.buttons = []
        for i, glyph in enumerate(["\ue8b7", "\ue716"]):
            tk.Label(
                body,
                text=glyph,
                bg="white",
                fg="#574aba",
                font=("Segoe MDL2 Assets", -15),
            ).pack(side="left", padx=(7, 0))
            b = tk.Menubutton(
                body,
                font=("Microsoft YaHei UI", -13),
                bg="white",
                fg="#192434",
                activebackground="#f0edff",
                cursor="hand2",
                bd=0,
                padx=6,
            )
            b.pack(side="left", fill="y")
            m = tk.Menu(b, tearoff=False, font=("Microsoft YaHei UI", -14))
            m.config(postcommand=lambda j=i, menu=m: self.populate(j, menu))
            b.configure(menu=m)
            self.buttons.append(b)
            tk.Frame(body, width=1, height=16, bg="#e1e6ed").pack(side="left")
        self.follow = tk.Button(
            body,
            bd=0,
            padx=6,
            font=("Microsoft YaHei UI", -13),
            cursor="hand2",
            command=self.switch,
        )
        self.follow.pack(side="left", fill="y")
        self.privacy = tk.Button(
            body,
            bd=0,
            padx=8,
            cursor="hand2",
            font=("Microsoft YaHei UI", -13),
            command=self.toggle_private,
        )
        self.privacy.pack(side="left", fill="y")
        self.expand = self.button(body, "展开", self.toggle_details)
        self.expand.pack(side="left", fill="y")
        tk.Button(
            body,
            text="×",
            fg="#56667b",
            bg="white",
            bd=0,
            padx=8,
            font=("Segoe UI", -17),
            cursor="hand2",
            command=self.hide,
        ).pack(side="left")
        line = tk.Frame(w, bg="white", padx=7, pady=2)
        line.pack(fill="x")
        self.caption = tk.Label(
            line, bg="white", fg="#524d69", anchor="w", font=("Microsoft YaHei UI", -12)
        )
        self.caption.pack(side="left", fill="x", expand=True)
        self.reason = self.button(line, "", self.explain)
        self.reason.pack(side="right")
        self.details = tk.Frame(w, bg="#f6f5fd", padx=10, pady=10)
        self.expanded = False
        self.compact_position = None
        self.summary = tk.Label(
            self.details,
            bg=self.details["bg"],
            fg="#484362",
            font=("Microsoft YaHei UI", -13),
            anchor="w",
            justify="left",
            wraplength=345,
        )
        self.summary.pack(fill="x", pady=(0, 7))
        actions = tk.Frame(self.details, bg=self.details["bg"])
        actions.pack(fill="x")
        self.shortcuts = {}
        for index, title in [
            (1, "项目词"),
            (3, "对象词"),
            (8, "会话绑定"),
            (7, "隐私与排除"),
        ]:
            control = self.button(actions, title, lambda n=index: self.goto(n))
            control.pack(side="left", expand=True, fill="x", padx=2, ipady=3)
            self.shortcuts[index] = control
        self.update()
        w.update_idletasks()
        self.place(
            int(app.cfg.get("mini_x", w.winfo_screenwidth() - w.winfo_reqwidth() - 32)),
            int(app.cfg.get("mini_y", w.winfo_screenheight() - 154)),
        )
        if self.enabled.get():
            w.deiconify()

    @staticmethod
    def button(parent, text, command):
        return tk.Button(
            parent,
            text=text,
            font=("Microsoft YaHei UI", -13),
            bg="#f0edff",
            fg="#5141aa",
            activebackground="#e2def8",
            activeforeground="#4231a0",
            bd=0,
            cursor="hand2",
            padx=8,
            pady=3,
            command=command,
        )

    def goto(self, page):
        self.show()
        self.app.open(page)

    def explain(self):
        self.show()
        self.app.show_home()
        self.app.dashboard.inspect()

    def toggle_details(self):
        self.expanded = not self.expanded
        self.expand.config(text="收起" if self.expanded else "展开")
        if self.expanded:
            self.compact_position = (self.w.winfo_x(), self.w.winfo_y())
            self.details.pack(fill="x")
        else:
            self.details.pack_forget()
        self.fit()
        if not self.expanded and self.compact_position:
            self.place(*self.compact_position)
            self.compact_position = None

    def fit(self):
        w = self.w
        x, y = w.winfo_x(), w.winfo_y()
        w.update_idletasks()
        self.place(x, y)

    def switch(self):
        self.app.auto.set(not self.app.auto.get())
        self.app.configure_scenes()
        if self.app.auto.get() and not any(v.get() for v in self.app.sources.values()):
            self.show()
            self.app.open(8)

    def toggle_private(self):
        self.app.private.set(not self.app.private.get())
        self.app.apply_policy()

    def update(self, state=None):
        private = self.app.private.get()
        self.privacy.config(
            text="无痕中" if private else "无痕",
            fg="white" if private else "#56667b",
            bg="#574aba" if private else "white",
        )
        a = self.app
        self.follow.config(
            text="自动" if a.auto.get() else "手动",
            fg="#574aba" if a.auto.get() else "#56667b",
            bg="#f0edff" if a.auto.get() else "white",
        )
        # Both menus always edit the same manual project. Automatic overrides
        # are shown on their own line so a menu cannot edit the wrong contact.
        labels = [
            a.project.get(),
            a.person.get() if a.person.get() != "未选择" else "项目通用",
        ]
        if state:
            self.caption.configure(text=f"{state.source}   {state.scope}")
            self.reason.configure(
                text=state.title + "  ›", fg="#944916" if state.issue else "#5141aa"
            )
            self.summary.configure(text=state.detail)
        for b, s in zip(self.buttons, labels):
            b.config(text=(s if len(s) <= 10 else s[:5] + "…" + s[-4:]) + "  ▾")
        if self.w.winfo_ismapped():
            self.fit()

    def populate(self, i, m):
        a = self.app
        m.delete(0, "end")
        project = a.project.get()
        items = ["未选择", *a.book.people(project)] if i else a.book.projects()
        for name in items:
            m.add_radiobutton(
                label=name,
                value=name,
                variable=a.person if i else a.project,
                command=lambda j=i, p=project: self.manual(j, p),
            )
        m.add_separator()
        if a.auto.get():
            m.add_command(label="手选会关闭自动切换", state="disabled")
        m.add_command(
            label="管理对话对象…" if i else "新建项目…", command=lambda: self.manage(i)
        )
        m.add_command(label="会话绑定…", command=self.links)
        m.add_command(label="打开控制中心", command=self.show)

    def links(self):
        self.show()
        self.app.open(8)

    def manual(self, index, project):
        a = self.app
        if a.auto.get():
            a.auto.set(False)
            a.configure_scenes()
        if index:
            if project != a.project.get():
                a.project.set(project)
                a.role.set("自动识别")
            a.sync()
            a.docs.refresh()
        else:
            self.select_project()

    def select_project(self):
        if self.app.project.get() != self.app.route.project:
            self.app.change_project()

    def show(self):
        self.app.r.deiconify()
        self.app.r.lift()

    def manage(self, i):
        self.show()
        if i:
            self.app.open(3)
        else:
            self.app.create_project()

    def place(self, x, y):
        w = self.w
        x = max(0, min(x, w.winfo_screenwidth() - w.winfo_reqwidth()))
        y = max(0, min(y, w.winfo_screenheight() - w.winfo_reqheight() - 50))
        w.geometry(f"+{x}+{y}")

    def start(self, e):
        self.origin = e.x_root, e.y_root, self.w.winfo_x(), self.w.winfo_y()
        self.drag = False

    def move(self, e):
        x, y, l, t = self.origin
        if abs(e.x_root - x) + abs(e.y_root - y) > 4:
            self.drag = True
        if self.drag:
            self.place(l + e.x_root - x, t + e.y_root - y)

    def release(self, e):
        if not self.drag:
            return self.show()
        self.compact_position = None
        self.app.book.save("mini_x", self.w.winfo_x())
        self.app.book.save("mini_y", self.w.winfo_y())

    def hide(self):
        self.enabled.set(False)
        self.toggle()

    def toggle(self):
        self.app.book.save("mini", int(self.enabled.get()))
        if self.enabled.get():
            self.w.deiconify()
            self.fit()
        else:
            self.w.withdraw()
