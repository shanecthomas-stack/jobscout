"""Look and feel: a dark, glassy theme on top of Quasar."""
from nicegui import ui

ACCENT = "#7c5cff"
ACCENT2 = "#22d3ee"

CSS = r"""
:root {
  --bg: #070a12; --panel: rgba(20, 26, 40, .72); --panel-solid: #121826; --line: rgba(148, 163, 184, .12);
  --text: #e6e9f2; --muted: #8b93a7; --accent: #7c5cff; --accent2: #22d3ee;
  --grad: linear-gradient(135deg, #7c5cff 0%, #4f8cff 50%, #22d3ee 100%);
}
html, body { background: var(--bg) !important; color: var(--text);
  font-family: "Segoe UI Variable Text", "Segoe UI", Inter, system-ui, sans-serif; }
body::before { content: ""; position: fixed; inset: 0; z-index: -1; pointer-events: none;
  background:
    radial-gradient(900px 500px at 10% -10%, rgba(124, 92, 255, .18), transparent 60%),
    radial-gradient(800px 500px at 100% 0%, rgba(34, 211, 238, .10), transparent 60%),
    radial-gradient(700px 600px at 50% 120%, rgba(79, 140, 255, .08), transparent 60%); }
.nicegui-content { padding: 0 !important; }
.q-page-container { overflow-x: hidden; }
.q-page > .nicegui-content > .q-column, .nicegui-content > .nicegui-column { box-sizing: border-box; max-width: 100%; }
::-webkit-scrollbar { width: 10px; height: 10px; }
::-webkit-scrollbar-thumb { background: rgba(148,163,184,.18); border-radius: 10px; border: 2px solid transparent; background-clip: padding-box; }
::-webkit-scrollbar-track { background: transparent; }

.glass { background: var(--panel); border: 1px solid var(--line); border-radius: 16px;
  backdrop-filter: blur(14px); box-shadow: 0 10px 30px rgba(0,0,0,.25); }
.q-card.glass { color: var(--text); }
.muted { color: var(--muted); }
.h-title { font-family: "Segoe UI Variable Display", "Segoe UI", system-ui; font-weight: 650; letter-spacing: -.02em; }
.grad-text { background: var(--grad); -webkit-background-clip: text; background-clip: text; color: transparent; }
.grad-btn { background: var(--grad) !important; color: white !important; border-radius: 12px !important;
  font-weight: 600; letter-spacing: .01em; box-shadow: 0 6px 20px rgba(124,92,255,.35); text-transform: none !important; }
.ghost-btn { border-radius: 12px !important; text-transform: none !important; color: var(--text) !important;
  background: rgba(148,163,184,.08) !important; border: 1px solid var(--line); }

/* navigation rail */
.rail { background: rgba(10, 13, 22, .85) !important; border-right: 1px solid var(--line) !important; }
.nav-item { display: flex; align-items: center; gap: 12px; padding: 10px 14px; border-radius: 12px; margin: 2px 10px;
  color: var(--muted); cursor: pointer; transition: all .15s ease; font-weight: 500; text-decoration: none; }
.nav-item:hover { background: rgba(148,163,184,.08); color: var(--text); }
.nav-item.active { background: linear-gradient(90deg, rgba(124,92,255,.22), rgba(34,211,238,.06)); color: white;
  box-shadow: inset 2px 0 0 var(--accent); }
.logo-mark { width: 34px; height: 34px; border-radius: 10px; background: var(--grad); display: grid; place-items: center;
  box-shadow: 0 6px 18px rgba(124,92,255,.45); }

/* stat tiles */
.stat { padding: 18px 20px; min-width: 170px; flex: 1; position: relative; overflow: hidden; }
.stat .num { font-size: 34px; font-weight: 700; letter-spacing: -.03em; line-height: 1.1; }
.stat .lbl { color: var(--muted); font-size: 12.5px; text-transform: uppercase; letter-spacing: .08em; }
.stat::after { content: ""; position: absolute; right: -30px; top: -30px; width: 110px; height: 110px; border-radius: 50%;
  background: var(--glow, rgba(124,92,255,.18)); filter: blur(10px); }

/* score ring */
.ring { --p: 0; --c: #7c5cff; width: 44px; height: 44px; border-radius: 50%; display: grid; place-items: center; flex: none;
  background: conic-gradient(var(--c) calc(var(--p) * 1%), rgba(148,163,184,.14) 0); }
.ring > span { width: 34px; height: 34px; border-radius: 50%; background: #0e1320; display: grid; place-items: center;
  font-weight: 700; font-size: 13px; }
.ring.lg { width: 64px; height: 64px; } .ring.lg > span { width: 52px; height: 52px; font-size: 18px; }

/* selecting tiles, and the résumé queue */
.pick { position: absolute; top: -7px; left: -7px; width: 22px; height: 22px; border-radius: 50%; display: grid;
  place-items: center; cursor: pointer; opacity: 0; background: var(--panel-solid); border: 2px solid var(--muted);
  color: transparent; transition: opacity .12s; z-index: 1; }
.pick .material-icons { font-size: 15px; }
.jcard:hover .pick, .pick:focus-visible, .picking .pick { opacity: 1; }
.jcard.picked { border-color: #22d3ee; background: rgba(34,211,238,.1); }
.jcard.picked .pick { background: #22d3ee; border-color: #22d3ee; color: #06202a; }
.pick-bar { position: fixed; bottom: 22px; left: 232px; right: 0; z-index: 2000; display: flex; justify-content: center;
  pointer-events: none; }
body.ask-open .pick-bar { right: 430px; }
.pick-bar > .glass { pointer-events: auto; background: var(--panel-solid); padding: 10px 14px; }
.chip.busy { background: rgba(34,211,238,.16); color: #a5f3fc; font-weight: 600; }
.chip.bad { background: rgba(248,113,113,.16); color: #fecaca; font-weight: 600; }

/* kanban */
.board { display: flex; gap: 14px; overflow-x: auto; padding-bottom: 12px; align-items: flex-start; }
.lane { width: 290px; flex: none; padding: 12px; min-height: 240px; max-height: calc(100vh - 210px); overflow-y: auto;
  transition: background .15s, border-color .15s; }
.lane.drag-over { background: rgba(124,92,255,.12); border-color: rgba(124,92,255,.55); }
.lane-head { display: flex; align-items: center; gap: 8px; margin: 2px 4px 12px; font-weight: 600; }
.lane-sort { justify-content: space-between; gap: 4px; margin: -6px 0 8px; }
.lane-sort .q-btn { color: var(--muted) !important; font-weight: 500; }
.lane-dot { width: 9px; height: 9px; border-radius: 50%; box-shadow: 0 0 10px currentColor; }
.lane-count { margin-left: auto; font-size: 12px; color: var(--muted); background: rgba(148,163,184,.1);
  padding: 1px 8px; border-radius: 99px; }
.jcard { position: relative; padding: 12px 12px 10px; margin-bottom: 10px; border-radius: 14px; cursor: grab; background: rgba(23,30,46,.9);
  border: 1px solid var(--line); transition: transform .12s ease, border-color .12s, box-shadow .12s; }
.jcard:hover { transform: translateY(-2px); border-color: rgba(124,92,255,.5); box-shadow: 0 10px 24px rgba(0,0,0,.35); }
.jcard.unseen { border-color: rgba(124,92,255,.75); box-shadow: 0 0 0 1px rgba(124,92,255,.35), 0 0 18px rgba(124,92,255,.22); }
.jcard.unseen.fresh-resume { border-color: rgba(52,211,153,.8);
  box-shadow: 0 0 0 1px rgba(52,211,153,.35), 0 0 18px rgba(52,211,153,.2); }
.new-pill { font-size: 10px; font-weight: 700; letter-spacing: .06em; text-transform: uppercase; padding: 1px 7px;
  border-radius: 99px; background: rgba(124,92,255,.25); color: #ddd6fe; white-space: nowrap; }
.fresh-resume .new-pill { background: rgba(52,211,153,.22); color: #bbf7d0; }
.nav-count { margin-left: auto; min-width: 22px; padding: 1px 7px; border-radius: 99px; font-size: 11px;
  font-weight: 700; text-align: center; background: rgba(124,92,255,.85); color: white; }
.chip.due { background: rgba(250,204,21,.18); color: #fde68a; font-weight: 600; }
.chip.src { display: inline-flex; align-items: center; gap: 5px; }
.chip.src i { width: 7px; height: 7px; border-radius: 50%; display: inline-block; }
.jcard .co { font-size: 12px; color: var(--muted); font-weight: 600; text-transform: uppercase; letter-spacing: .05em; }
.jcard .ti { font-weight: 600; line-height: 1.3; margin-top: 2px; }
.chip { font-size: 11px; padding: 2px 8px; border-radius: 99px; background: rgba(148,163,184,.1); color: #cbd5e1;
  white-space: nowrap; }
.chip.warn { background: rgba(250,204,21,.12); color: #fde68a; }
.chip.ok { background: rgba(52,211,153,.12); color: #a7f3d0; }
.chip.acc { background: rgba(124,92,255,.16); color: #c4b5fd; }

/* tables */
.q-table__container { background: transparent !important; color: var(--text); }
.q-table thead tr th { color: var(--muted); font-weight: 600; text-transform: uppercase; font-size: 11.5px; letter-spacing: .06em; }
.q-table tbody tr { cursor: pointer; }
.q-table tbody tr:hover td { background: rgba(124,92,255,.07); }
.q-table td, .q-table th { border-color: var(--line) !important; }

/* detail panel */
.detail { width: min(980px, 92vw) !important; max-width: none !important; height: 100vh; border-radius: 18px 0 0 18px !important;
  background: rgba(13, 17, 28, .97) !important; border-left: 1px solid var(--line); color: var(--text); }
.section-h { font-size: 12px; text-transform: uppercase; letter-spacing: .09em; color: var(--muted); font-weight: 700; margin: 4px 0 6px; }
.bul li { margin: 4px 0 6px 0; line-height: 1.45; }
.preview-frame { width: 100%; height: calc(100vh - 290px); border: 0; border-radius: 12px; background: white; }
.diff { max-height: 320px; overflow: auto; font-family: "Cascadia Code", Consolas, monospace; font-size: 12px; line-height: 1.5;
  background: rgba(5,8,14,.6); border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; }
.dl { white-space: pre-wrap; overflow-wrap: anywhere; }
.dl.del { background: rgba(248,113,113,.14); }
.dl.add { background: rgba(52,211,153,.14); }
.timeline-dot { width: 10px; height: 10px; border-radius: 50%; margin-top: 6px; flex: none; }

/* run console */
.console { font-family: "Cascadia Code", Consolas, monospace; font-size: 12.5px; background: rgba(5,8,14,.85) !important;
  border-radius: 12px; border: 1px solid var(--line); }
.pulse { width: 9px; height: 9px; border-radius: 50%; background: #34d399; box-shadow: 0 0 0 0 rgba(52,211,153,.7);
  animation: pulse 1.6s infinite; }
@keyframes pulse { 0% { box-shadow: 0 0 0 0 rgba(52,211,153,.6);} 70% { box-shadow: 0 0 0 10px rgba(52,211,153,0);} 100% { box-shadow: 0 0 0 0 rgba(52,211,153,0);} }
.funnel-bar { height: 10px; border-radius: 99px; background: var(--grad); }
.q-field--outlined .q-field__control { border-radius: 12px; }
.q-tab { text-transform: none; font-weight: 600; }
.cm-editor { border-radius: 12px; font-size: 13.5px; }
"""


def apply() -> None:
    ui.dark_mode(True)
    ui.colors(primary=ACCENT, secondary=ACCENT2, accent=ACCENT, dark="#0d111c", dark_page="#070a12",
              positive="#34d399", negative="#f87171", warning="#facc15", info="#38bdf8")
    ui.add_css(CSS)


def score_color(score: int | None) -> str:
    if score is None:
        return "#64748b"
    if score >= 80:
        return "#34d399"
    if score >= 70:
        return "#22d3ee"
    if score >= 60:
        return "#a78bfa"
    return "#64748b"


def ring(score: int | None, large: bool = False) -> None:
    s = score if score is not None else 0
    ui.html(f'<div class="ring{" lg" if large else ""}" style="--p:{s};--c:{score_color(score)}">'
            f'<span>{score if score is not None else "–"}</span></div>')
