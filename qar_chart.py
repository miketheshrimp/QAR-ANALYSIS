# -*- coding: utf-8 -*-
"""QAR landing analysis: RA 200 ft -> reverser deploy. Chart + summary.

Reads a QAR export xlsx (FINAL APP + FLARE,LANDING), renders the standard
multi-panel chart and returns a summary dict. File Time column is UTC;
chart axis shows Beijing time (UTC+8).
"""
import json
import math
import os
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm

_HERE = os.path.dirname(os.path.abspath(__file__))
for _f in ("NotoSansCJKsc-Regular.otf", "NotoSansCJKsc-Bold.otf"):
    _p = os.path.join(_HERE, "fonts", _f)
    if os.path.exists(_p):
        fm.fontManager.addfont(_p)
_available = {f.name for f in fm.fontManager.ttflist}
for _name in ("Noto Sans CJK SC", "Microsoft YaHei", "SimHei"):
    if _name in _available:
        plt.rcParams["font.family"] = _name
        break
plt.rcParams["axes.unicode_minus"] = False


def _subcols(df, base):
    cols = [base] + [f"{base}.{i}" for i in range(1, 16)
                     if f"{base}.{i}" in df.columns]
    return [c for c in cols if c in df.columns]


def _series(df, base, r0, r1, t0):
    """Return (t_seconds_from_t0, values) at the channel's native rate."""
    cols = _subcols(df, base)
    if not cols:
        return None, None
    n = len(cols)
    t, v = [], []
    for i in range(r0, r1 + 1):
        vals = df.loc[i, cols].to_numpy(dtype=float)
        for k, x in enumerate(vals):
            t.append((i - r0) + k / n)
            v.append(x)
    return np.array(t), np.array(v)


def _wow_series(df, base, r0, r1):
    cols = _subcols(df, base)
    if not cols:
        return None, None
    n = len(cols)
    t, v = [], []
    for i in range(r0, r1 + 1):
        vals = df.loc[i, cols].astype(str).to_numpy()
        for k, x in enumerate(vals):
            t.append((i - r0) + k / n)
            v.append(1.0 if x == "GROUND" else 0.0)
    return np.array(t), np.array(v)


def _first_time(t, v, pred):
    for ti, vi in zip(t, v):
        if pred(vi):
            return float(ti)
    return None


def analyze(xlsx_path, meta, png_path):
    """meta: dict with flightNo, segment, acno, flightDateUtc.
    Returns summary dict."""
    df = pd.read_excel(xlsx_path, sheet_name="QAR参数信息", header=0)
    times = df["Time"].astype(str).to_numpy()
    height = df["HEIGHT"].to_numpy(dtype=float)

    # window: first HEIGHT<=200 -> reverser + 4 s (or touchdown + 10 s)
    r_start = next((i for i in range(len(df)) if height[i] <= 200), 0)
    r_td = next((i for i in range(max(1, r_start), len(df))
                 if height[i] <= 0 and height[i - 1] > 0), len(df) - 1)
    trdp = df["ENG1TRDP"].astype(str).to_numpy() if "ENG1TRDP" in df else np.array([])
    r_rev = next((i for i in range(max(0, r_td - 2), len(df))
                  if trdp[i] == "TRUE"), None) if len(trdp) else None
    r_end = min(len(df) - 1, (r_rev + 4) if r_rev is not None else r_td + 10)
    t0_str = times[r_start]
    h0, m0, s0 = (int(x) for x in t0_str.split(":"))
    base_sec = h0 * 3600 + m0 * 60 + s0  # UTC seconds of window start

    def T(row, frac=0.0):
        return (row - r_start) + frac

    # channels
    t_h, v_h = _series(df, "HEIGHT", r_start, r_end, base_sec)
    t_g, v_g = _series(df, "ACCVERT", r_start, r_end, base_sec)
    t_pi, v_pi = _series(df, "PITCH", r_start, r_end, base_sec)
    # vertical speed: IVVR is all-NaN in some exports; fall back to IVV_C
    iv_base = "IVVR"
    if "IVVR" not in df.columns or df["IVVR"].notna().sum() == 0:
        iv_base = "IVV_C" if "IVV_C" in df.columns else "IVVR"
    t_iv, v_iv = _series(df, iv_base, r_start, r_end, base_sec)
    t_ias, v_ias = _series(df, "IAS", r_start, r_end, base_sec)
    t_gs, v_gs = _series(df, "GS_C", r_start, r_end, base_sec)
    t_wl, v_wl = _wow_series(df, "GEARWOWL", r_start, r_end)
    t_wr, v_wr = _wow_series(df, "GEARWOWR", r_start, r_end)
    t_wn, v_wn = _wow_series(df, "GEARWOWN", r_start, r_end)
    t_sp, v_sp = _series(df, "SPDBRKANGLE", r_start, r_end, base_sec)
    t_t1, v_t1 = _series(df, "ENG1TLA", r_start, r_end, base_sec)
    _, v_t2 = _series(df, "ENG2TLA", r_start, r_end, base_sec)
    v_tla = (v_t1 + v_t2) / 2 if v_t1 is not None and v_t2 is not None else v_t1
    t_n1, v_n1 = _series(df, "ENG1N1", r_start, r_end, base_sec)

    vref = None
    if "VREF" in df.columns:
        vv = df["VREF"].iloc[r_start:r_td + 1]
        vv = vv[vv > 0]
        if len(vv):
            vref = float(vv.iloc[-1])

    # events (seconds from window start)
    # 50 ft crossing interpolated between 1 Hz HEIGHT samples (Gemini-reviewed
    # 2026-12-30): first-sample<=50 put the line where RA already read 41 ft
    def _cross_time(t_arr, v_arr, level):
        if t_arr is None:
            return None
        for i in range(len(t_arr)):
            if not np.isfinite(v_arr[i]) or v_arr[i] > level:
                continue
            if i == 0:
                return float(t_arr[0])
            # walk back over NaNs to the last sample above the level
            j = i - 1
            while j >= 0 and not np.isfinite(v_arr[j]):
                j -= 1
            if j < 0 or v_arr[j] <= level or v_arr[j] == v_arr[i]:
                return float(t_arr[i])
            frac = (v_arr[j] - level) / (v_arr[j] - v_arr[i])
            return float(t_arr[j] + frac * (t_arr[i] - t_arr[j]))
        return None

    t_50 = _cross_time(t_h, v_h, 50)
    t_wow_main = None
    for t_w, v_w in ((t_wl, v_wl), (t_wr, v_wr)):
        if t_w is not None:
            tt = _first_time(t_w, v_w, lambda x: x >= 1)
            if tt is not None and (t_wow_main is None or tt < t_wow_main):
                t_wow_main = tt
    t_wow_nose = _first_time(t_wn, v_wn, lambda x: x >= 1) if t_wn is not None else None
    t_sp_full = _first_time(t_sp, v_sp, lambda x: x >= 40) if t_sp is not None else None
    t_sp_start = _first_time(t_sp, v_sp, lambda x: x >= 10) if t_sp is not None else None
    # first spoiler deployment = true touchdown moment (Mike 2026-12-29):
    # armed baseline is ~1.7 deg, so >=5 deg is unambiguously deploying
    t_sp_first = _first_time(t_sp, v_sp, lambda x: x >= 5) if t_sp is not None else None
    t_rev = T(r_rev) if r_rev is not None else None
    t_td = T(r_td)

    def at(t_arr, v_arr, tt):
        if t_arr is None or tt is None:
            return None
        i = int(np.argmin(np.abs(t_arr - tt)))
        return float(v_arr[i])

    def at_interp(t_arr, v_arr, tt):
        if t_arr is None or tt is None:
            return None
        ok = np.isfinite(v_arr)
        if ok.sum() < 2:
            return at(t_arr, v_arr, tt)
        return float(np.interp(tt, t_arr[ok], v_arr[ok]))

    ias_td = at(t_ias, v_ias, t_wow_main if t_wow_main is not None else t_td)
    summary = {
        "flightNo": meta.get("flightNo"),
        "segment": meta.get("segment"),
        "acno": meta.get("acno"),
        "flightDateUtc": meta.get("flightDateUtc"),
        "toffTimeUtc": meta.get("toffTimeUtc"),
        "tdwnTimeUtc": meta.get("tdwnTimeUtc"),
        "vref": vref,
        "flap": float(df["FLAP_LEVER_C"].iloc[r_td]) if "FLAP_LEVER_C" in df else None,
        "gw_lb": float(df["GW"].iloc[r_td]) if "GW" in df else None,
        "ias_200ft": at(t_ias, v_ias, 0),
        "ias_50ft": at_interp(t_ias, v_ias, t_50),
        "ias_touchdown": ias_td,
        "ias_minus_vref": (ias_td - vref) if (ias_td is not None and vref) else None,
        "gs_touchdown": at(t_gs, v_gs, t_wow_main if t_wow_main is not None else t_td),
        "sink_touchdown_fpm": at(t_iv, v_iv, t_td),
        "pitch_touchdown": at(t_pi, v_pi, t_wow_main if t_wow_main is not None else t_td),
        "flare_50ft_to_td_s": (t_td - t_50) if t_50 is not None else None,
        "spoiler_delay_s": (t_sp_start - t_wow_main)
            if (t_sp_start is not None and t_wow_main is not None) else None,
        "reverser_after_td_s": (t_rev - t_td) if t_rev is not None else None,
        "wind_200ft": [float(df["WINDDIRR"].iloc[r_start]),
                       float(df["WINDSPDR"].iloc[r_start])]
            if "WINDDIRR" in df else None,
        "wind_td": [float(df["WINDDIRR"].iloc[r_td]),
                    float(df["WINDSPDR"].iloc[r_td])]
            if "WINDDIRR" in df else None,
    }
    if t_sp_first is not None:
        _tot = int(round(base_sec + 8 * 3600 + t_sp_first)) % 86400
        summary["true_td_time_beijing"] = \
            f"{_tot // 3600:02d}:{_tot // 60 % 60:02d}:{_tot % 60:02d}"
        summary["true_td_g"] = at(t_g, v_g, t_sp_first)
        summary["true_td_ias"] = at(t_ias, v_ias, t_sp_first)
        summary["true_td_gs"] = at(t_gs, v_gs, t_sp_first)
        summary["true_td_pitch"] = at(t_pi, v_pi, t_sp_first)
        summary["true_td_sink_fpm"] = at(t_iv, v_iv, t_sp_first)
        summary["true_td_height_ft"] = at(t_h, v_h, t_sp_first)
        summary["true_td_before_wow_s"] = \
            float(t_wow_main - t_sp_first) if t_wow_main is not None else None
    peak_t = peak_v = None
    if v_g is not None:
        _m = (t_g >= t_td - 2) & (t_g <= t_td + 6)
        i_pk = int(np.nanargmax(np.where(_m, v_g, np.nan)))
        peak_t, peak_v = float(t_g[i_pk]), float(v_g[i_pk])
        summary["peak_g"] = float(v_g[i_pk])
        summary["peak_g_after_spoiler_full_s"] = \
            float(t_g[i_pk] - t_sp_full) if t_sp_full is not None else None
        summary["peak_g_after_first_wow_s"] = \
            float(t_g[i_pk] - t_wow_main) if t_wow_main is not None else None

    # ---- chart ----
    panels = []
    panels.append(("height", 1.0))
    if v_g is not None:
        panels.append(("g", 1.0))
    if v_pi is not None:
        panels.append(("pitch", 1.0))
    if v_iv is not None:
        panels.append(("ivvr", 1.0))
    panels.append(("speed", 1.0))
    panels.append(("wow", 0.7))
    panels.append(("spoiler", 1.2))
    fig, axs = plt.subplots(len(panels), 1, figsize=(13, 2.35 * len(panels) + 1.5),
                            sharex=True,
                            gridspec_kw={"hspace": 0.12,
                                         "height_ratios": [p[1] for p in panels]})
    if len(panels) == 1:
        axs = [axs]
    ax = {name: axs[i] for i, (name, _) in enumerate(panels)}
    title = (f"{meta.get('flightNo','')} / {meta.get('acno','')} — 落地过程 "
             f"{meta.get('flightDateUtc','')} {meta.get('segment','')}"
             f"（无线电高度200英尺 → 反推打开；时间北京时间，文件时间为UTC）")
    fig.suptitle(title, fontsize=13, fontweight="bold", y=0.99)

    a = ax["height"]
    a.plot(t_h, v_h, color="#1f6fb2", lw=1.6)
    a.set_ylabel("高度 (英尺)", fontsize=11)
    a.set_ylim(-8, 215)
    a.grid(True, alpha=0.3)

    if "g" in ax:
        a = ax["g"]
        a.plot(t_g, v_g, color="#2e7d32", lw=0.9)
        a.axhline(1.0, color="gray", ls=":", lw=1)
        _m = (t_g >= t_td - 2) & (t_g <= t_td + 6)
        i_pk = int(np.nanargmax(np.where(_m, v_g, np.nan)))
        a.plot([t_g[i_pk]], [v_g[i_pk]], marker="o", ms=10, mfc="none",
               mec="#c0392b", mew=2.2)
        a.annotate(f"峰值 {v_g[i_pk]:.2f}g", xy=(t_g[i_pk], v_g[i_pk]),
                   xytext=(t_g[i_pk] + 1.2, v_g[i_pk] + 0.06), fontsize=10,
                   color="#c0392b", fontweight="bold",
                   arrowprops=dict(arrowstyle="->", color="#c0392b", lw=1.4))
        a.set_ylabel("垂直过载 (g)", fontsize=11)
        a.set_ylim(min(0.4, np.nanmin(v_g) - 0.1), max(1.7, v_g[i_pk] + 0.25))
        a.grid(True, alpha=0.3)

    if "pitch" in ax:
        a = ax["pitch"]
        a.plot(t_pi, v_pi, color="#b25a1f", lw=1.2)
        a.axhline(0, color="gray", ls=":", lw=1)
        a.set_ylabel("俯仰姿态 (度)", fontsize=11)
        a.set_ylim(-1.5, max(6, np.nanmax(v_pi) + 1))
        a.grid(True, alpha=0.3)

    if "ivvr" in ax:
        a = ax["ivvr"]
        a.plot(t_iv, v_iv, color="#6c3483", lw=1.2, marker=".", ms=3)
        a.axhline(0, color="gray", ls=":", lw=1)
        lo = min(-900, np.nanmin(v_iv) - 60)
        a.set_ylim(lo, 120)  # normal orientation: descent downward (Mike 2026-12-29)
        a.set_ylabel("垂直速度 (ft/min)", fontsize=11)
        a.grid(True, alpha=0.3)

    a = ax["speed"]
    a.plot(t_ias, v_ias, color="#b25a1f", lw=1.4, label="IAS")
    if t_gs is not None:
        a.plot(t_gs, v_gs, color="#888888", lw=1.2, label="GS")
    if vref:
        a.axhline(vref, color="red", ls="--", lw=1.2, alpha=0.8)
        a.text(0.3, vref + 1.5, f"Vref {vref:.0f}", color="red", fontsize=10)
    if ias_td is not None:
        tt = t_wow_main if t_wow_main is not None else t_td
        a.plot([tt], [ias_td], marker="o", ms=9, mfc="none", mec="#c0392b", mew=2)
        lbl = f"接地 {ias_td:.0f} kt"
        if vref:
            lbl += f"（Vref{ias_td - vref:+.0f}）"
        a.annotate(lbl, xy=(tt, ias_td), xytext=(tt + 1.0, ias_td - 9),
                   fontsize=10, color="#c0392b", fontweight="bold",
                   arrowprops=dict(arrowstyle="->", color="#c0392b", lw=1.4))
    a.set_ylabel("速度 (kt)", fontsize=11)
    a.grid(True, alpha=0.3)
    a.legend(loc="upper right", fontsize=9, framealpha=0.9)

    a = ax["wow"]
    if t_wl is not None:
        a.step(t_wl, v_wl, where="post", color="#c0392b", lw=2.0, label="左主轮")
    if t_wr is not None:
        a.step(t_wr, v_wr, where="post", color="#2980b9", lw=1.6, label="右主轮")
    if t_wn is not None:
        a.step(t_wn, v_wn, where="post", color="#27ae60", lw=1.6, label="前轮")
    a.set_yticks([0, 1])
    a.set_yticklabels(["AIR", "GROUND"])
    a.set_ylim(-0.35, 1.5)
    a.grid(True, alpha=0.3)
    a.set_ylabel("空地逻辑", fontsize=11)
    a.legend(loc="upper left", fontsize=9, framealpha=0.9)

    a = ax["spoiler"]
    if t_sp is not None:
        a.plot(t_sp, v_sp, color="#16a085", lw=1.8)
    a2 = a.twinx()
    if v_tla is not None:
        a2.plot(t_t1, v_tla, color="#8e44ad", lw=1.4)
        a2.axhline(36.0, color="#8e44ad", ls=":", lw=1.2, alpha=0.7)
        a2.text(0.3, 37.5, "慢车位（自动扰流板逻辑认可）", color="#8e44ad",
                fontsize=9, ha="left")
    if t_n1 is not None:
        a2.plot(t_n1, v_n1, color="#e67e22", lw=1.2, ls="--")
    a.set_ylabel("扰流板 (度)", fontsize=11, color="#16a085")
    a2.set_ylabel("油门杆 (度) / N1 (%)", fontsize=11, color="#8e44ad")
    a.set_ylim(0, 50)
    a2.set_ylim(20, 62)
    a.grid(True, alpha=0.3)

    events = [(0.0, "200英尺", "#888888")]
    if t_50 is not None:
        events.append((t_50, "50英尺", "#888888"))
    if t_wow_main is not None:
        events.append((t_wow_main, "主轮接通", "#c0392b"))
    if t_sp_full is not None:
        events.append((t_sp_full, "减速板放满", "#e67e22"))
    if t_wow_nose is not None:
        events.append((t_wow_nose, "前轮接通", "#2980b9"))
    if t_rev is not None:
        events.append((t_rev, "反推打开", "#2c3e50"))
    for a_ in axs:
        for te, _lbl, color in events:
            a_.axvline(te, color=color, ls="--", lw=1, alpha=0.55)

    # true touchdown: first spoiler deployment, with all data at that instant
    if t_sp_first is not None:
        for a_ in axs:
            a_.axvline(t_sp_first, color="#d6336c", ls="-", lw=1.6, alpha=0.85)
        _tot = int(round(base_sec + 8 * 3600 + t_sp_first)) % 86400
        _ts = f"{_tot // 3600:02d}:{_tot // 60 % 60:02d}:{_tot % 60:02d}"
        def _wow(t_w, v_w):
            v = at(t_w, v_w, t_sp_first)
            return "GROUND" if v is not None and v >= 1 else "AIR"
        _ias = at(t_ias, v_ias, t_sp_first)
        _lines = [f"真正接地（减速板首展）{_ts}"]
        _g = at(t_g, v_g, t_sp_first)
        if _g is not None:
            _lines.append(f"垂直过载 {_g:.2f}g")
        if _ias is not None:
            _s = f"IAS {_ias:.0f} kt"
            if vref:
                _s += f"（Vref{_ias - vref:+.0f}）"
            _gs = at(t_gs, v_gs, t_sp_first)
            if _gs is not None:
                _s += f"  GS {_gs:.0f} kt"
            _lines.append(_s)
        _pi = at(t_pi, v_pi, t_sp_first)
        _iv = at(t_iv, v_iv, t_sp_first)
        if _pi is not None and _iv is not None:
            _lines.append(f"俯仰 {_pi:.2f}°  下降率 {_iv:.0f} ft/min")
        _h = at(t_h, v_h, t_sp_first)
        _sp = at(t_sp, v_sp, t_sp_first)
        if _h is not None and _sp is not None:
            _lines.append(f"高度 {_h:.0f} ft  减速板 {_sp:.1f}°")
        _tla = at(t_t1, v_tla, t_sp_first)
        _n1 = at(t_n1, v_n1, t_sp_first)
        if _tla is not None and _n1 is not None:
            _lines.append(f"油门杆 {_tla:.1f}°  N1 {_n1:.1f}%")
        _lines.append(f"WOW 左{_wow(t_wl, v_wl)} 右{_wow(t_wr, v_wr)} "
                      f"前{_wow(t_wn, v_wn)}")
        ax["height"].text(
            0.99, 0.97, "\n".join(_lines), transform=ax["height"].transAxes,
            ha="right", va="top", fontsize=9.5, color="#d6336c",
            bbox=dict(boxstyle="round,pad=0.4", fc="white", ec="#d6336c",
                      alpha=0.92))

    def fmt(x, pos):
        tot = int(round(base_sec + 8 * 3600 + x)) % 86400
        return f"{tot // 3600:02d}:{tot // 60 % 60:02d}:{tot % 60:02d}"

    axs[-1].set_xlim(0, r_end - r_start)
    axs[-1].set_xlabel("时间（北京时间）", fontsize=11)
    axs[-1].xaxis.set_major_formatter(plt.FuncFormatter(fmt))
    for a_ in axs:
        a_.tick_params(labelsize=9)
    fig.savefig(png_path, dpi=150, bbox_inches="tight")
    plt.close(fig)

    # ---- web data JSON (qar.228311.xyz) ----
    def _pack(t_arr, v_arr, nd=2):
        if t_arr is None or v_arr is None:
            return None
        return {
            "t": [round(float(x), 3) for x in t_arr],
            "v": [None if (x is None or (isinstance(x, float) and math.isnan(x)))
                  else round(float(x), nd) for x in v_arr],
        }

    _events = [{"t": 0.0, "label": "200英尺", "color": "#888888", "kind": "event"}]
    for _t, _lbl, _c in ((t_50, "50英尺", "#888888"),
                         (t_wow_main, "主轮接通", "#c0392b"),
                         (t_sp_full, "减速板放满", "#e67e22"),
                         (t_wow_nose, "前轮接通", "#2980b9"),
                         (t_rev, "反推打开", "#2c3e50")):
        if _t is not None:
            _events.append({"t": round(float(_t), 3), "label": _lbl,
                            "color": _c, "kind": "event"})
    if t_sp_first is not None:
        _events.append({"t": round(float(t_sp_first), 3),
                        "label": "真正接地（减速板首展）",
                        "color": "#d6336c", "kind": "true_td"})
    _events.sort(key=lambda e: e["t"])

    _data = {
        "summary": summary,
        "base_beijing_sec": base_sec + 8 * 3600,
        "duration_s": float(r_end - r_start),
        "vref": vref,
        "peak_g": ({"t": round(peak_t, 3), "v": round(peak_v, 3)}
                   if peak_t is not None else None),
        "events": _events,
        "series": {
            "height": _pack(t_h, v_h, 1),
            "g": _pack(t_g, v_g, 3),
            "pitch": _pack(t_pi, v_pi, 2),
            "ivvr": _pack(t_iv, v_iv, 0),
            "ias": _pack(t_ias, v_ias, 1),
            "gs": _pack(t_gs, v_gs, 1),
            "wow_l": _pack(t_wl, v_wl, 0),
            "wow_r": _pack(t_wr, v_wr, 0),
            "wow_n": _pack(t_wn, v_wn, 0),
            "spoiler": _pack(t_sp, v_sp, 1),
            "tla": _pack(t_t1, v_tla, 1),
            "n1": _pack(t_n1, v_n1, 1),
        },
    }
    # every remaining channel, so the web viewer can offer a switch for
    # anything the export recorded (Mike 2026-12-29). Numeric channels as-is;
    # discrete channels mapped to 0/1 when their values are unambiguous.
    _POS = {"GROUND", "TRUE", "ENGAGED", "ENGAGE", "ON", "SELECTED",
            "DEPLOYED", "LIGHT ON", "DOWN", "KEYED", "SELECT"}
    _NEG = {"AIR", "-", "NOT ARM", "NOT ARMED", "NOT ENGAGE", "NOT DEPLOY",
            "NOT UP", "UP", "NOT_KEYED", "NO Deicing", "NO NAV PAT", "nan"}
    _done = {"HEIGHT", "ACCVERT", "PITCH", "IVVR", "IAS", "GS_C",
             "GEARWOWL", "GEARWOWR", "GEARWOWN", "SPDBRKANGLE",
             "Time", "FLIGHT_PHASE"}
    _bases = []
    for _c in df.columns:
        _b = str(_c).split(".")[0]
        if _b not in _bases:
            _bases.append(_b)
    for _b in _bases:
        if _b in _done:
            continue
        _key = _b.lower()
        if _key in _data["series"]:
            continue
        _cols = _subcols(df, _b)
        try:
            _t, _v = _series(df, _b, r_start, r_end, base_sec)
            if _v is not None and np.isfinite(_v).any():
                _data["series"][_key] = _pack(_t, _v, 3)
            continue
        except (ValueError, TypeError):
            pass
        _vals = set(df.loc[r_start:r_end, _cols].astype(str).to_numpy().ravel())
        if _vals and _vals <= (_POS | _NEG):
            _n = len(_cols)
            _t, _v = [], []
            for _i in range(r_start, r_end + 1):
                _row = df.loc[_i, _cols].astype(str).to_numpy()
                for _k, _x in enumerate(_row):
                    _t.append((_i - r_start) + _k / _n)
                    _v.append(1.0 if _x in _POS else 0.0)
            _data["series"][_key] = _pack(np.array(_t), np.array(_v), 0)

    # RA descent rate: derivative of radio altitude (Mike 2026-12-29).
    # IVV comes from barometric pressure change and lags; the RA slope is
    # the instantaneous physical sink rate over the runway. HEIGHT is 1 Hz
    # integer feet, so use a least-squares slope over a +-1.5 s window
    # (4 samples) to tame quantization, output ft/min.
    if t_h is not None and len(t_h) >= 3:
        _rate = []
        for _i in range(len(t_h)):
            _m = np.abs(t_h - t_h[_i]) <= 1.5
            _tt, _vv = t_h[_m], v_h[_m]
            _ok = np.isfinite(_vv)
            if _ok.sum() >= 2 and _tt[_ok].max() > _tt[_ok].min():
                _slope = np.polyfit(_tt[_ok], _vv[_ok], 1)[0]
                _rate.append(_slope * 60.0)
            else:
                _rate.append(float("nan"))
        _data["series"]["ra_rate"] = _pack(t_h, np.array(_rate), 0)

    _json_path = png_path.replace("_chart.png", "_data.json")
    if _json_path == png_path:
        _json_path = png_path + ".json"
    with open(_json_path, "w", encoding="utf-8") as _f:
        json.dump(_data, _f, ensure_ascii=False, separators=(",", ":"))
    summary["data"] = os.path.basename(_json_path)
    return summary
