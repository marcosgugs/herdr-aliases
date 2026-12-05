// Terminal aliases: name → command/script, available in every tab.
// alias_tool.py validates and writes (the herdr-alias agent skill uses the same script).
import { View, div } from "gpui-kit";
import { v_flex, h_flex, InputState, Input, TextareaState, Textarea } from "gpui-base";
import { exec, appHome, theme, settings, props, closeOverlay, checking, window } from "herdr";

const PARAM = /\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?::([^}]*))?\}\}/g;
// On Windows `python3` is usually the Microsoft Store's stub, which runs and installs nothing:
// the launcher comes first there, then `python`.
const PYTHONS = () => (window()?.platform === "windows" ? [["py", "-3"], ["python"], ["python3"]] : [["python3"]]);

export default class Aliases extends View {
  init(_props, cx) {
    this.items = [];
    this.sel = null; // name of the alias being edited; null = a new one
    this.errors = [];
    this.warnings = [];
    this.status = "";
    this.busy = false;
    this.force = false; // the last save came back with warnings only: the next click saves anyway
    this.confirmDelete = false;
    this.search = InputState.new({ placeholder: "Search…" });
    this.name = InputState.new({ placeholder: "!gpl" });
    this.command = TextareaState.new({ placeholder: "git pull --rebase {{remote:origin}} {{branch}}", rows: 9 });
    this.description = InputState.new({ placeholder: "Optional" });
    this.tags = InputState.new({ placeholder: "git, deploy" });
    this.search.on("change", (_e, cx) => cx.notify());
    for (const s of [this.name, this.command, this.description, this.tags]) {
      // The text changed: the old warnings (and "save anyway") no longer apply.
      s.on("change", (_e, cx) => { this.errors = []; this.warnings = []; this.status = ""; this.force = false; this.confirmDelete = false; cx.notify(); });
    }
    this.name.on("submit", (_e, cx) => this.save(cx));
    if (checking()) return;
    this.reload(cx);
    this.name.focus();
    cx.timer.after(600, () => this.name.focus());
  }

  // The Python to run the script with: the first that answers. Asked once, with a command that
  // changes nothing, so a save is never tried a second time with another one.
  async findPython() {
    for (const py of PYTHONS()) {
      try {
        const r = await exec(py[0], [...py.slice(1), "-c", "import sys; print(sys.version_info >= (3, 9))"], { timeout: 15000 });
        if (r.code === 0 && r.stdout.trim() === "True") return py;
      } catch {}
    }
    return null;
  }

  async tool(args, timeout = 30000) {
    try {
      this.python ??= await this.findPython();
      if (!this.python) return { ok: false, errors: ["Python 3.9 or newer was not found (python3, or py / python on Windows)."], warnings: [] };
      const [python, ...first] = this.python;
      const r = await exec(python, [...first, `${appHome()}/mods/aliases/alias_tool.py`, ...args], { timeout });
      return JSON.parse(r.stdout);
    } catch (e) {
      return { ok: false, errors: [`Could not run alias_tool.py: ${e?.message ?? e}`], warnings: [] };
    }
  }

  reload(cx) {
    cx.spawn(async (cx) => {
      const r = await this.tool(["list"]);
      this.items = r.aliases ?? [];
      if (!r.ok) this.errors = r.errors ?? [];
      cx.notify();
    });
  }

  select(a) {
    this.name.set_value(a?.name ?? "");
    this.command.set_value(a?.command ?? "");
    this.description.set_value(a?.description ?? "");
    this.tags.set_value((a?.tags ?? []).join(", "));
    this.sel = a?.name ?? null;
    this.errors = [];
    this.warnings = [];
    this.status = "";
    this.force = false;
    this.confirmDelete = false;
    (a ? this.command : this.name).focus();
  }

  save(cx) {
    if (this.busy) return;
    const name = this.name.value().trim();
    // --key=value: a value that starts with "-" can't become an option of the script.
    const args = ["save", `--name=${name}`, `--command=${this.command.value()}`,
      `--description=${this.description.value()}`, `--tags=${this.tags.value()}`];
    if (this.sel) args.push(`--old-name=${this.sel}`);
    if (this.force) args.push("--force"); // second click, with the warnings on screen
    this.busy = true;
    this.status = "Checking…";
    cx.notify();
    cx.spawn(async (cx) => {
      const r = await this.tool(args);
      this.busy = false;
      this.errors = r.errors ?? [];
      this.warnings = r.ok ? [] : r.warnings ?? [];
      this.force = !r.ok && !this.errors.length && this.warnings.length > 0;
      this.status = r.ok ? `“${name}” saved. It works in every terminal from its next prompt.` : "";
      if (r.ok) {
        this.sel = name;
        this.items = (await this.tool(["list"])).aliases ?? this.items;
      }
      cx.notify();
    });
  }

  remove(cx) {
    if (!this.confirmDelete) { this.confirmDelete = true; cx.notify(); return; }
    const name = this.sel;
    cx.spawn(async (cx) => {
      await this.tool(["remove", `--name=${name}`]);
      this.items = (await this.tool(["list"])).aliases ?? [];
      this.select(null);
      this.status = `“${name}” deleted.`;
      cx.notify();
    });
  }

  importWarp(cx) {
    if (this.busy) return;
    this.busy = true;
    this.errors = [];
    this.warnings = [];
    this.force = false;
    this.status = "Importing from Warp…";
    cx.notify();
    cx.spawn(async (cx) => {
      // Each alias is looked up in an interactive shell: a few seconds apiece.
      const r = await this.tool(["import-warp"], 300000);
      this.busy = false;
      this.errors = r.errors ?? [];
      this.warnings = (r.skipped ?? []).map((s) => `Skipped ${s.name}: ${s.reasons.join(" ")}`);
      this.status = r.ok ? `Imported ${r.imported.length} from Warp${r.imported.length ? `: ${r.imported.join(", ")}` : ""}.` : "";
      this.items = (await this.tool(["list"])).aliases ?? this.items;
      cx.notify();
    });
  }

  render() {
    const t = theme();
    const mono = settings()?.font_family ?? "JetBrains Mono";
    const warn = t.ansi3 ?? t.working;
    const q = this.search.value().trim().toLowerCase();
    const shown = this.items.filter((a) => !q || [a.name, a.command, a.description, ...(a.tags ?? [])].join("\n").toLowerCase().includes(q));
    const params = [...new Map([...this.command.value().matchAll(PARAM)].reverse().map((m) => [m[1], m[2]]))].reverse();

    const field = (state) => Input.new(state).w_full().h(32).px(10).rounded(7).border_1().border_color(t.input)
      .bg(t.background).text_size(12.5).text_color(t.foreground);
    const label = (text) => div().pt(12).pb(5).text_size(11.5).text_color(t.dim).child(text);
    const button = (id, text, action, kind = "plain") => h_flex().id(id).h(30).px(13).items_center().flex_none().rounded(7)
      .border_1().border_color(kind === "primary" ? t.solid : t.input).bg(kind === "primary" ? t.solid : t.raised)
      .text_color(kind === "primary" ? t.solid_foreground : kind === "danger" ? t.blocked : t.foreground)
      .text_size(12).font_medium().cursor_pointer().hover((s) => s.opacity(0.85))
      .on_click((_e, cx) => action(cx)).child(text);
    const message = (text, color, i) => div().id(`msg-${i}`).w_full().px(10).py(7).rounded(7).border_1().border_color(color)
      .text_size(12).text_color(color).whitespace_normal().child(text);

    const row = (a) => {
      const on = a.name === this.sel;
      return v_flex().id(`alias-${a.name}`).w_full().flex_none().px(10).py(7).gap(2).rounded(7).cursor_pointer()
        .bg(on ? t.selected : t.popover).hover((s) => s.bg(on ? t.selected : t.hover))
        .on_click((_e, cx) => { this.select(a); cx.notify(); })
        .child(h_flex().gap(6).items_center()
          .child(div().font_family(mono).text_size(12.5).font_semibold().truncate().child(a.name))
          .children((a.tags ?? []).map((tag) => div().px(5).rounded(4).bg(t.raised).text_size(10.5).text_color(t.muted).flex_none().child(tag))))
        .child(div().font_family(mono).text_size(11).text_color(t.dim).truncate().child(a.description || a.command.split("\n")[0]));
    };

    const list = v_flex().w(290).flex_none().h_full().p(12).gap(8).border_r(1).border_color(t.border)
      .child(h_flex().gap(8).items_center().child(div().flex_1().min_w(0).child(field(this.search)))
        .child(button("al-new", "+ New", (cx) => { this.select(null); cx.notify(); })))
      .child(v_flex().id("al-list").flex_1().min_h(0).gap(2).overflow_y_scrollbar()
        .children(shown.map(row))
        .when(!shown.length, (el) => el.child(div().p(10).text_size(12).text_color(t.dim).whitespace_normal()
          .child(this.items.length ? "Nothing found." : "No aliases yet. Fill in the form and save."))));

    const usage = params.length
      ? `Usage: ${this.name.value().trim() || "alias"} ${params.map(([p, d]) => (d === undefined ? `<${p}>` : `[${p}=${d}]`)).join(" ")}  ·  a missing one without a default is asked for in the terminal.`
      : "Parameters: {{name}} or {{name:default}}. Without parameters, what you type after the alias goes at the end of the command.";

    const form = v_flex().id("al-form").flex_1().min_w(0).h_full().px(18).pb(16).overflow_y_scrollbar()
      .child(label("Name (what you type in the terminal; start it with ! to never clash, e.g. !gpl)"))
      .child(field(this.name).font_family(mono))
      .child(label("Command or script"))
      .child(Textarea.new(this.command).w_full().px(10).py(7).rounded(7).border_1().border_color(t.input).bg(t.background)
        .font_family(mono).text_size(12.5).text_color(t.foreground))
      .child(div().pt(6).text_size(11.2).text_color(t.dim).whitespace_normal().child(usage))
      .child(h_flex().gap(12).items_start()
        .child(v_flex().flex_1().min_w(0).child(label("Description")).child(field(this.description)))
        .child(v_flex().w(220).flex_none().child(label("Tags (comma separated)")).child(field(this.tags))))
      .child(v_flex().pt(12).gap(6)
        .children(this.errors.map((e, i) => message(e, t.blocked, `e${i}`)))
        .children(this.warnings.map((w, i) => message(w, warn, `w${i}`)))
        .when(Boolean(this.status), (el) => el.child(div().text_size(12).text_color(t.muted).whitespace_normal().child(this.status))))
      .child(h_flex().pt(14).gap(8).items_center()
        .when(Boolean(this.sel), (el) => el.child(button("al-del", this.confirmDelete ? "Confirm delete" : "Delete", (cx) => this.remove(cx), "danger")))
        .child(div().flex_1())
        .child(button("al-save", this.busy ? "Working…" : this.force ? "Save anyway" : this.sel ? "Save" : "Create alias", (cx) => this.save(cx), "primary")));

    return v_flex().id("aliases").size_full().bg(t.popover).text_color(t.foreground)
      .child(h_flex().h(46).flex_none().px(18).gap(10).items_center().border_b(1).border_color(t.border)
        .child(div().text_size(15).font_semibold().child("Aliases"))
        .child(div().flex_1().text_size(11.5).text_color(t.dim).truncate().child("Named commands, in every terminal tab"))
        .child(button("al-import", "Import from Warp", (cx) => this.importWarp(cx)))
        .child(div().id("al-close").px(6).text_size(11).text_color(t.dim).cursor_pointer()
          .on_click(() => closeOverlay(props()?.overlay)).child("Esc")))
      .child(h_flex().flex_1().min_h(0).items_start().child(list).child(form));
  }
}
