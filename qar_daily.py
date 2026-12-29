# -*- coding: utf-8 -*-
"""QAR daily extraction + landing analysis (runs on Windows).

Daily noon: log in to qar.hnair.net (SSO + TRAINGO OCR service), enumerate
the previous Beijing day's flights, export FINAL APP + FLARE,LANDING QAR
for each, analyze RA 200 ft -> reverser, save xlsx + chart + summary.

Credentials are read from a local JSON config at runtime
(see credentials()) and never printed. Usage:
    python qar_daily.py                # Beijing yesterday (+ day before, UTC)
    python qar_daily.py --date 2026-12-28   # single UTC date, no date filter
"""
import os, sys, time, json, base64, uuid, urllib.request, subprocess
import datetime as dt

BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "output")
LOGS = os.path.join(BASE, "logs")
STATE_FILE = os.path.join(BASE, "state.json")
os.makedirs(OUT, exist_ok=True)
os.makedirs(LOGS, exist_ok=True)

ALL_PHASES = ['INTER FLT', 'ENG START', 'TAXI OUT', 'TAKE OFF', 'INIT CLIMB',
              'CLIMB,CRUISE', 'LVL CHANGE', 'DESCENT', 'APPROACH', 'FINAL APP',
              'FLARE,LANDING', 'TAXI IN', 'GO AROUND']
KEEP = {'FINAL APP', 'FLARE,LANDING'}
STATUS = ",".join(p for p in ALL_PHASES if p not in KEEP)

_logf = None
def log(s):
    line = f"{dt.datetime.now():%H:%M:%S} {s}"
    print(line, flush=True)
    if _logf:
        _logf.write(line + "\n")
        _logf.flush()

# ---------- OCR service (same as TRAINGO) ----------
def ocr_up():
    try:
        with urllib.request.urlopen("http://127.0.0.1:9898/", timeout=3) as r:
            return r.status == 200
    except Exception:
        return False

def ensure_ocr():
    if ocr_up():
        log("OCR service already up")
        return True
    svc = os.path.join(BASE, "traingo-ocr-service.py")
    logf = open(os.path.join(LOGS, "ocr-service.log"), "ab")
    subprocess.Popen([sys.executable, svc], stdout=logf, stderr=logf,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(20):
        time.sleep(1)
        if ocr_up():
            log("OCR service started")
            return True
    log("OCR service failed to start")
    return False

def credentials():
    """Read {"username": ..., "password": ...} from a local JSON file.
    Path: $QAR_CREDENTIALS_FILE, else ~/qar-config.json. Never printed."""
    path = os.environ.get("QAR_CREDENTIALS_FILE") or os.path.join(
        os.path.expanduser("~"), "qar-config.json")
    with open(path, encoding="utf-8-sig") as f:
        cfg = json.load(f)
    return (cfg.get("username") or "").strip(), (cfg.get("password") or "").strip()

def ocr_captcha(page):
    tmp = os.path.join(BASE, "captcha-tmp.png")
    img = page.locator("img#code").first
    if img.count() == 0 or not img.is_visible():
        return ""
    time.sleep(1)
    img.screenshot(path=tmp)
    with open(tmp, "rb") as f:
        data = f.read()
    req = urllib.request.Request("http://127.0.0.1:9898/ocr", data=data,
                                 headers={"Content-Type": "image/png"}, method="POST")
    with urllib.request.urlopen(req, timeout=25) as resp:
        obj = json.loads(resp.read().decode("utf-8"))
    return "".join(ch for ch in (obj.get("result") or "") if ch.isdigit())

def type_into(page, selector, value):
    el = page.locator(selector).first
    el.click(timeout=8000); time.sleep(0.4)
    el.press("Control+A"); el.press("Backspace"); time.sleep(0.2)
    el.press_sequentially(value, delay=50, timeout=20000); time.sleep(0.4)

def login(page):
    ensure_ocr()
    username, password = credentials()
    page.goto("https://qar.hnair.net/DAP/index.do",
              wait_until="domcontentloaded", timeout=60000)
    time.sleep(4)
    if "sso.hnair.net" not in (page.url or ""):
        log("already logged in")
        return True
    for attempt in range(1, 4):
        log(f"login submit attempt {attempt}")
        type_into(page, "#username", username)
        type_into(page, "#password", password)
        code_ok = False
        for ct in range(1, 11):
            code = ocr_captcha(page)
            log(f"  captcha try {ct}: {code!r}")
            if len(code) != 4:
                page.locator("img#code").first.click(timeout=5000)
                time.sleep(2)
                continue
            type_into(page, "#rand", code)
            time.sleep(1.5)
            state = page.evaluate("""() => {
                const ok = document.querySelector('#verifyok');
                const err = document.querySelector('#verifyerr');
                const vis = e => !!(e && (e.offsetWidth || e.offsetHeight));
                return {ok: vis(ok), err: vis(err)};
            }""")
            if state["err"] and not state["ok"]:
                log("  captcha rejected by page, refreshing")
                page.locator("img#code").first.click(timeout=5000)
                time.sleep(2)
                continue
            code_ok = True
            break
        if not code_ok:
            log("  captcha never verified, refreshing page")
            page.reload(wait_until="domcontentloaded", timeout=60000)
            time.sleep(4)
            continue
        page.locator("input[type=submit]").first.click(timeout=8000)
        for _ in range(15):
            time.sleep(2)
            if "sso.hnair.net" not in (page.url or ""):
                log(f"login ok: {page.url}")
                time.sleep(3)
                return True
        log(f"login attempt {attempt} failed")
        time.sleep(2)
    return False

# ---------- overview navigation ----------
def open_overview(ctx, page):
    fl = page.frame_locator('iframe[id^="reportlist"]')
    card = fl.locator("text=飞行品质监控总览").first
    card.wait_for(state="visible", timeout=60000)
    with ctx.expect_page(timeout=30000) as pop:
        card.click(timeout=10000)
    page = pop.value
    # wait for query panel inputs
    outer = page.frame_locator('iframe[src*="openreport"]')
    outer.locator('input[id^="cus_"][type="text"]').first.wait_for(
        state="visible", timeout=60000)
    time.sleep(3)
    return page, outer

def param_inputs(outer):
    return outer.locator("body").evaluate("""() => {
        const out = {};
        document.querySelectorAll('input[type=hidden][name]').forEach(h => {
            if (h.id.startsWith('hid_cus_') && !h.id.startsWith('hid_cus_cascade_')) {
                const visId = h.id.replace('hid_', '');
                const vis = document.getElementById(visId);
                out[h.name] = {visId, value: vis ? vis.value : null, hidValue: h.value};
            }
        });
        return out;
    }""")

def select_options(outer):
    """Return list of {value, options:[{v,t}]} for the 8 panel selects."""
    return outer.locator("body").evaluate("""() => {
        const sels = document.querySelectorAll('select');
        return Array.from(sels).map(sel => ({value: sel.value,
            options: Array.from(sel.options).map(o => ({v: o.value, t: o.text}))}));
    }""")

# select indices in panel DOM order
SEL_DATE, SEL_ORG, SEL_ACTYPE, SEL_FLEET, SEL_PILOT, SEL_FLIGHT, SEL_SEGMENT, SEL_PHASE = range(8)

def click_dropdown_item(outer, input_id, item_text):
    outer.locator(f"#{input_id}").click(timeout=10000)
    time.sleep(1.5)
    items = outer.locator("li", has_text=item_text)
    for i in range(items.count()):
        el = items.nth(i)
        try:
            if el.is_visible() and el.inner_text().strip() == item_text:
                el.click(timeout=8000)
                return True
        except Exception:
            pass
    # close dropdown
    try:
        outer.locator(f"#{input_id}").click(timeout=5000)
    except Exception:
        pass
    return False

def wait_cascade(outer, sel_idx, old_options, timeout=15):
    """Wait until the select's options are non-empty and differ from
    old_options (cascade briefly clears options while reloading)."""
    t_end = time.time() + timeout
    cur = old_options
    while time.time() < t_end:
        time.sleep(1)
        try:
            cur = select_options(outer)[sel_idx]["options"]
        except Exception:
            continue
        if cur and [o["v"] for o in cur] != [o["v"] for o in old_options]:
            return cur
    return cur

def fq_frame(outer):
    return outer.frame_locator('iframe[src*="fq_mo1016"]')

def fq_state(outer):
    try:
        return fq_frame(outer).locator("body").evaluate("""() => {
            const g = id => { const e = document.querySelector('#' + id);
                              return e ? e.value : null; };
            const pts = document.querySelectorAll('[data-point]');
            let ty = null;
            for (const el of pts) {
                if (el.tydata && el.tydata.info_id) {
                    const tj = el.tyjson || {}; const scalars = {};
                    for (const k in tj) if (typeof tj[k] !== 'object') scalars[k] = tj[k];
                    ty = {tydata: el.tydata, tj: scalars};
                    break;
                }
            }
            return {flightDate: g('flightDate'), flightQuNo: g('flightQuNo'),
                    flightSegment: g('flightSegment'), acno: g('acno'),
                    tofftimeutc: g('tofftimeutc'), orgId: g('orgId'),
                    nPoints: pts.length, ty};
        }""")
    except Exception:
        return None

def wait_fq(outer, date, flight, timeout=90):
    t_end = time.time() + timeout
    last = None
    while time.time() < t_end:
        st = fq_state(outer)
        last = st
        if st and st["flightDate"] == date and st["flightQuNo"] == flight \
                and st["ty"] and st["nPoints"] > 0:
            return st
        time.sleep(2)
    log(f"  wait_fq timeout, last={last and {k: last[k] for k in ('flightDate','flightQuNo','nPoints')}}")
    return last

def export_flight(outer, st):
    td, tj = st["ty"]["tydata"], st["ty"]["tj"]
    param = (f"?uuid={uuid.uuid4()}&orgId={st['orgId']}&infoId={td['info_id']}"
             f"&metricId={td['metric_id']}&table={td['p_table_nm']}"
             f"&metricType={tj.get('metricType','')}&acType={tj.get('acType','')}"
             f"&acTypeBig={tj.get('acTypeBig','')}&status={STATUS}")
    res = fq_frame(outer).locator("body").evaluate("""async (el, param) => {
        const uri = 'qaranalysis/exportByInfoNew.do' + param;
        const r = await fetch(uri, {credentials: 'include',
            headers: {'If-Modified-Since': '0'}});
        const buf = await r.arrayBuffer();
        let bin = '';
        const bytes = new Uint8Array(buf);
        for (let i = 0; i < bytes.length; i += 32768)
            bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 32768));
        return {status: r.status, type: r.headers.get('Content-Type'),
                disposition: r.headers.get('Content-Disposition'),
                size: buf.byteLength, b64: btoa(bin)};
    }""", param)
    return res

# ---------- main ----------
def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {"processed": {}}

def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)

def main():
    global _logf
    _logf = open(os.path.join(LOGS, f"qar-{dt.datetime.now():%Y%m%d-%H%M}.log"),
                 "a", encoding="utf-8")
    args = sys.argv[1:]
    single_date = None
    if "--date" in args:
        single_date = args[args.index("--date") + 1]
    bj_now = dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))
    bj_yesterday = (bj_now - dt.timedelta(days=1)).date()
    if single_date:
        target_dates = [single_date]
        bj_cutoff = None  # no Beijing-date filter in override mode
    else:
        target_dates = [(bj_yesterday - dt.timedelta(days=1)).isoformat(),
                        bj_yesterday.isoformat()]
        bj_cutoff = bj_yesterday
    log(f"=== QAR daily run, Beijing now {bj_now:%Y-%m-%d %H:%M}, "
        f"target UTC dates {target_dates}, cutoff {bj_cutoff} ===")

    state = load_state()
    report = {"run_at_beijing": bj_now.isoformat(), "target_dates": target_dates,
              "new_flights": [], "skipped": [], "errors": []}

    from playwright.sync_api import sync_playwright
    from qar_chart import analyze

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=False,
            args=["--no-first-run", "--disable-features=Translate",
                  "--disable-session-crashed-bubble", "--disable-save-password-bubble"])
        ctx = browser.new_context(viewport={"width": 1600, "height": 1000})
        page = ctx.new_page()
        try:
            if not login(page):
                report["errors"].append("login failed")
                log("LOGIN FAILED")
                return report
            page, outer = open_overview(ctx, page)
            log("overview open")

            for date in target_dates:
                params = param_inputs(outer)
                if params["flightDate"]["hidValue"] != date:
                    old_flights = select_options(outer)[SEL_FLIGHT]["options"]
                    if not click_dropdown_item(outer, params["flightDate"]["visId"], date):
                        log(f"[{date}] date item not found in dropdown")
                        report["errors"].append(f"{date}: date not selectable")
                        continue
                    wait_cascade(outer, SEL_FLIGHT, old_flights)
                    time.sleep(2)
                # acType filter can hide segments of other-type flights
                # (e.g. B737-8); force 机型=全部 before enumerating.
                params = param_inputs(outer)
                if params["acType"]["hidValue"] != "ALL":
                    old_flights = select_options(outer)[SEL_FLIGHT]["options"]
                    if click_dropdown_item(outer, params["acType"]["visId"], "全部"):
                        wait_cascade(outer, SEL_FLIGHT, old_flights)
                        time.sleep(2)
                        log(f"[{date}] acType reset to ALL")
                    else:
                        log(f"[{date}] acType 全部 not clickable")
                flights = select_options(outer)[SEL_FLIGHT]["options"]
                flight_nos = [o["v"] for o in flights if o["v"]]
                log(f"[{date}] flights: {flight_nos}")
                if not flight_nos:
                    report["skipped"].append(f"{date}: no flights")
                    continue
                for flight in flight_nos:
                    params = param_inputs(outer)
                    if params["flightQuNo"]["hidValue"] != flight:
                        old_seg = select_options(outer)[SEL_SEGMENT]["options"]
                        if not click_dropdown_item(outer, params["flightQuNo"]["visId"], flight):
                            log(f"[{date} {flight}] flight item not clickable")
                            report["errors"].append(f"{date} {flight}: select failed")
                            continue
                        wait_cascade(outer, SEL_SEGMENT, old_seg)
                        time.sleep(2)
                    segments = select_options(outer)[SEL_SEGMENT]["options"]
                    log(f"[{date} {flight}] segments: {[(s['v'], s['t']) for s in segments]}")
                    if not segments:
                        report["errors"].append(f"{date} {flight}: no segments")
                        continue
                    for seg in segments:
                        key = f"{date}|{flight}|{seg['v']}"
                        if key in state["processed"]:
                            log(f"  {key} already processed, skip")
                            report["skipped"].append(key)
                            continue
                        params = param_inputs(outer)
                        if params["flightSegment"]["hidValue"] != seg["v"]:
                            if not click_dropdown_item(outer, params["flightSegment"]["visId"], seg["t"]):
                                log(f"  {key} segment item not clickable")
                                report["errors"].append(f"{key}: segment select failed")
                                continue
                            time.sleep(2)
                        outer.locator("button.refreshbtn").first.click(timeout=10000)
                        log(f"  {key} queried, waiting for data...")
                        time.sleep(4)  # fq iframe reloads; avoid stale-context race
                        st = wait_fq(outer, date, flight)
                        if st and st["ty"]:
                            time.sleep(2)
                            st2 = wait_fq(outer, date, flight, timeout=30)
                            if st2 and st2["ty"]:
                                st = st2
                        if not st or not st["ty"]:
                            report["errors"].append(f"{key}: fq data not loaded")
                            continue
                        tj = st["ty"]["tj"]
                        # Beijing departure-date filter (skip today's flights)
                        if bj_cutoff is not None and tj.get("toffTimeUtc"):
                            toff_bj = (dt.datetime.strptime(tj["toffTimeUtc"], "%Y-%m-%d %H:%M:%S")
                                       + dt.timedelta(hours=8)).date()
                            if toff_bj > bj_cutoff:
                                log(f"  {key} departs Beijing {toff_bj}, after cutoff, skip")
                                report["skipped"].append(f"{key} (Beijing {toff_bj})")
                                continue
                        try:
                            res = export_flight(outer, st)
                        except Exception as e:
                            log(f"  {key} export retry after: {e}")
                            time.sleep(4)
                            st = wait_fq(outer, date, flight, timeout=60)
                            res = export_flight(outer, st)
                        log(f"  {key} export status={res['status']} size={res['size']} "
                            f"disp={res['disposition']}")
                        if res["status"] != 200 or res["size"] < 10000:
                            report["errors"].append(f"{key}: export failed {res['status']}")
                            continue
                        fname = f"{flight}_{date}.xlsx"
                        if res["disposition"] and "filename=" in res["disposition"]:
                            fname = res["disposition"].split("filename=")[-1].strip().strip('"')
                        day_dir = os.path.join(OUT, date)
                        os.makedirs(day_dir, exist_ok=True)
                        xlsx_path = os.path.join(day_dir, fname)
                        with open(xlsx_path, "wb") as f:
                            f.write(base64.b64decode(res["b64"]))
                        seg_text = f"{tj.get('toffAirportIataId','')}-{tj.get('tdwnAirportIataId','')}"
                        meta = {"flightNo": flight, "segment": seg_text,
                                "acno": tj.get("acNo") or st["acno"],
                                "flightDateUtc": date,
                                "toffTimeUtc": tj.get("toffTimeUtc"),
                                "tdwnTimeUtc": tj.get("tdwnTimeUtc")}
                        png_name = f"{flight}_{seg_text}_{date}_chart.png"
                        png_path = os.path.join(day_dir, png_name)
                        try:
                            summary = analyze(xlsx_path, meta, png_path)
                        except Exception as e:
                            log(f"  {key} analyze failed: {e}")
                            report["errors"].append(f"{key}: analyze failed {e}")
                            summary = {"error": str(e)}
                        summary.update({"key": key, "xlsx": fname, "chart": png_name,
                                        "infoId": st["ty"]["tydata"]["info_id"]})
                        with open(os.path.join(day_dir, f"{flight}_{seg_text}_{date}_summary.json"),
                                  "w", encoding="utf-8") as f:
                            json.dump(summary, f, ensure_ascii=False, indent=1)
                        state["processed"][key] = {
                            "infoId": summary["infoId"], "xlsx": fname,
                            "chart": png_name, "at": bj_now.isoformat()}
                        save_state(state)
                        report["new_flights"].append(summary)
                        log(f"  {key} done: {fname}")
        except Exception as e:
            import traceback
            log("FATAL: " + traceback.format_exc())
            report["errors"].append(f"fatal: {e}")
        finally:
            browser.close()
    with open(os.path.join(OUT, "last_run.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    log(f"=== run done: {len(report['new_flights'])} new, "
        f"{len(report['skipped'])} skipped, {len(report['errors'])} errors ===")
    return report

if __name__ == "__main__":
    main()
