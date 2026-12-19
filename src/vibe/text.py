"""Text the MCP tools return (1.0.0: split from mcp_server, which registers the tools). Every
number here comes from the computed results passed in; nothing is recomputed."""

from vibe import data, market
from vibe import experiment as X
from vibe.fmt import num, pct
from vibe.patterns.wyckoff import WYCKOFF


def _name(symbol: str) -> str:
    n = data.stock_name(symbol)
    return f"{symbol}（{n}）" if n else symbol


def _pattern_table() -> str:
    from vibe.patterns.wyckoff import QUOTES
    from vibe.viewer.payload import threshold_text

    out = [
        "## 威科夫型態的事件與條件（docs/patterns/wyckoff.md）",
        "",
        "★ 為必要條件：全部通過事件才成立。其餘為輔助條件，只影響信心分數，調整其門檻不會改變事件數與命中率。",
    ]
    for e in WYCKOFF.events:
        at, quote = QUOTES[e.code]
        out += ["", f"### {e.code} {e.name}（影片 {at}）", "", f"概念：{quote}", ""]
        out += ["| params 鍵 | 條件 | 門檻 | 必要 |", "|---|---|---|---|"]
        out += [
            f"| `{e.code}.{c.name}` | {c.factor_expr} | {threshold_text(c.name, c.op, c.threshold)} "
            f"| {'★' if c.required else ''}{f'（組：{c.alt}）' if c.alt else ''}"
            f"{f'（僅 {c.when[0]} = {c.when[1]} 時）' if c.when else ''} |"
            for c in e.conditions
        ]
        if any(c.alt for c in e.conditions):
            out.append(
                "標有「組」的必要條件為擇一：未標組的必要條件全部通過，且至少一組的條件全部通過，事件才成立。"
            )
    out += [
        "",
        "### 前提失效（選用，預設不啟用；不是事件，不計入命中率）",
        "",
        "| params 鍵 | 條件 |",
        "|---|---|",
        "| `premise.days` | 拉升中（下跌中）連續 N 個交易日收盤低於（高於）ma60，且 ma60_slope < 0（> 0），只計入進入目前階段之後的 K 線；成立時不經派發（吸籌）事件，直接轉為下跌中（拉升中） |",
        "| `premise.atr` | 另外要求這些交易日的收盤與 ma60 的距離都至少為 k 個 atr20 |",
    ]
    return "\n".join(out)


def _applicability_text(symbol, a) -> str:
    rows = [
        f"- 20 日平均成交金額（期間中位數）：{a['turnover_median_20d'] / 1e6:,.2f} 百萬元（門檻 50.00 百萬元）",
        f"- 成交量與當日振幅的相關係數：{num(a['volume_range_corr'], 3)}（門檻 0.300）",
        f"- 資料長度：{a['bars']} 個交易日（門檻 250）",
        f"- 完整區間（SC→AR→ST 或 BC→AR→ST，未失效）：{a['complete_ranges']} 段",
    ]
    why = {
        "turnover": "成交金額不足",
        "corr": "量價相關性不足",
        "bars": "資料長度不足",
    }
    head = f"{_name(symbol)} 適用性：{a['verdict']}"
    if a["failed"]:
        head += "（" + "、".join(why[k] for k in a["failed"]) + "）"
    elif a["verdict"] == "勉強":
        head += "（前提通過，但期間內沒有完整區間）"
    return "\n".join([head, *rows])


LABEL_ROWS = 10  # label lists the latest events, ranges and phases; the dashboard has them all


def _ranges_text(symbol, bars, lab, last) -> str:
    from vibe import chips

    kind = {"accumulation": "吸籌區間", "distribution": "派發區間"}
    if not lab.ranges:
        return "區間：期間內沒有交易區間。"
    try:
        inst = market.source.institutional(symbol, bars.index[0].date().isoformat(), last)
        reason = None
    except chips.ChipsUnavailable as e:
        inst, reason = None, f"籌碼資料暫時無法取得（原因：{e}）"
    rows = [
        "區間（法人淨買超為三大法人合計，是主力的近似，不是主力本身）：",
        "| 種類 | 起日 | 迄日 | 下緣 | 上緣 | 法人淨買超（張） | 占成交量 | 覆蓋率 | 備註 |",
        "|---|---|---|---:|---:|---:|---:|---:|---|",
    ]
    if len(lab.ranges) > LABEL_ROWS:
        rows[0] = rows[0].replace(
            "區間（", f"區間（共 {len(lab.ranges)} 段，列最近 {LABEL_ROWS} 段；", 1
        )
    for r in lab.ranges[-LABEL_ROWS:]:
        note = [f"失效：{r.invalid}"] if r.invalid else []
        flow = None if inst is None else chips.range_flow(inst, bars, r.start, r.end, asof=last)
        if flow and flow["in_progress"]:
            note.append("區間進行中")
        if flow and flow["reason"]:
            note.append(flow["reason"])
        rows.append(
            f"| {kind[r.kind]} | {r.start} | {r.end or '—'} | {num(r.bottom, 2)} | {num(r.top, 2)} "
            f"| {'—' if flow is None else f'{flow["net_lots"]:,.0f}'} | {'—' if flow is None else pct(flow['net_ratio'])} "
            f"| {'—' if flow is None else pct(flow['coverage'])} | {'；'.join(note) or '—'} |"
        )
    if reason:
        rows.append(reason)
    return "\n".join(rows)


def _spans_text(lab) -> list[str]:
    return [f"- {s.state}：{s.start} 至 {s.end}" for s in lab.spans]


def _mark_line(m) -> str:
    kind = {"is": "是", "is_not": "不是", "action": "交易意圖"}[m["kind"]]
    src = {"chat": "對話", "dashboard": "dashboard"}[m["source"]] + (
        f"，{m['note']}" if m.get("note") else ""
    )
    tail = f"；處理結果：{m['outcome']}" if m["status"] == "discussed" else ""
    return (
        f"- #{m['id']} {m['symbol']} {m['date']} {kind} {m['label']}（{src}）「{m['quote']}」{tail}"
    )


def _pp(x) -> str:
    """A difference in percentage points."""
    return "—" if x is None else f"{x * 100:+.1f} 個百分點"


def _signal_text(rows, sample) -> list[str]:
    from vibe import strategies as S

    agg = S.aggregate(rows)
    out = [
        f"{sample}：訊號 {agg['n']} 次，命中 {pct(agg['hit_rate'])}，平常 {pct(agg['base_rate'])}，"
        f"差距 {_pp(agg['edge'])}。"
    ]
    out += [
        f"- {r['rule']}（{'看漲' if r['direction'] == 'up' else '看跌'}）：{r['n']} 次，"
        f"命中 {pct(r['hit_rate'])}，平常 {pct(r['base_rate'])}，差距 {_pp(r['edge'])}；"
        f"排除 {r['excluded']} 次"
        f"（觀察窗不足或尚未確定），20 根內重複 {r['repeated']} 次"
        for r in rows
    ]
    return out


def _phase_text(score, sample) -> list[str]:
    name = {"up": "上漲", "down": "下跌"}
    return [f"{sample}："] + [
        f"- {name[k]}：逐日精確率 {pct(v['precision'])}（平常 {pct(v.get('base'))}），"
        f"{name[k]}段被標到 {v['reached']}/{v['legs']}，"
        f"誤判段 {v['false']}"
        for k, v in score.items()
    ]


def _fund_line(row: dict) -> list[str]:
    """One short line when the fundamentals used have months without a report (0.6.0)."""
    gone = row.get("fund_missing") or {}
    if isinstance(gone, int):  # written between 0.6.0 part 1 and part 2: months only
        gone = {"rev": gone}
    parts = []
    if gone.get("rev"):
        parts.append(f"月營收缺 {gone['rev']} 個月")
    if gone.get("q"):
        parts.append(f"季財報缺 {gone['q']} 季")
    if not parts:
        return []
    return [f"基本面：{'、'.join(parts)}；缺漏期間自其可見日至下一次公布前，公式值為空白。"]


MODE_WORD = {"full": "全進全出", "staged": "分批進出"}

PERIOD_WORD = {"in": "樣本內", "out": "樣本外"}

SHOW_TRADES = 3  # the text lists the latest trades; the dashboard lists them all


def _step_text(s) -> str:
    if s["kind"] == "defer":
        return f"{s['date']} {s['text']}（{s['reason']}）：{s['days']} 日，{s['outcome']}"
    side = "買進" if s["kind"] == "buy" else "賣出"
    tail = f"，順延 {s['deferred_days']} 日" if s.get("deferred_days") else ""
    return (
        f"{s['date']} {side} {s['shares']:,} 股，開盤價 {s['price']:g}"
        f"（目標部位 {s['target']:.0%}，{s['reason']}{tail}）"
    )


def _backtest_text(slug, doc, row) -> str:
    r, m, b, t = (
        row["result"],
        row["result"]["strategy"],
        row["result"]["bh"],
        row["result"]["trades"],
    )
    out = [
        f"回測：〈{slug}〉v{row['version']}（{doc['name']}）・{_name(row['symbol'])}・"
        f"{MODE_WORD[r['mode']]}",
        f"標籤：{PERIOD_WORD[row['period']]}｜{r['dividends']}",
        f"交易期間 {r['start']} 至 {r['end']}；本金 1,000,000 元，收盤決定、隔日開盤以整股成交；手續費 "
        "0.1425%（最低 20 元），賣出證交稅 0.3%（ETF 0.1%），金額無條件捨去至元；漲跌停開盤鎖死時順延。",
    ]
    if row["skipped"]:
        out.append(
            f"指標暖機：第一個可交易日為 {row['first_tradable']}，比資料期間起日 {row['start']} 晚 "
            f"{row['skipped']} 個交易日；買進持有自同一天起算。"
        )
    rec = lambda x: x["mdd_recovery"] or "尚未回復"  # noqa: E731
    out += [
        "",
        "| 指標 | 策略 | 買進持有 |",
        "|---|---|---|",
        f"| 總報酬 | {pct(m['ret'])} | {pct(b['ret'])} |",
        f"| 年化報酬 | {pct(m['annualized'])} | {pct(b['annualized'])} |",
        f"| 最大回撤 | {pct(m['mdd'])} | {pct(b['mdd'])} |",
        f"| 回撤高點 → 低點 | {m['mdd_peak'] or '—'} → {m['mdd_trough'] or '—'} | "
        f"{b['mdd_peak'] or '—'} → {b['mdd_trough'] or '—'} |",
        f"| 回復日 | {rec(m)} | {rec(b)} |",
        f"| 年化波動 | {pct(m['volatility'])} | {pct(b['volatility'])} |",
        f"| Sharpe | {num(m['sharpe'])} | {num(b['sharpe'])} |",
        f"| Calmar | {num(m['calmar'])} | {num(b['calmar'])} |",
        "",
        f"交易：{t['count']} 筆已平倉"
        + (f"（另有 {t['open']} 筆期末未平倉，按最後收盤計）" if t["open"] else "")
        + f"；勝率 {pct(t['win_rate'])}，賺賠比 {num(t['payoff'])}，獲利因子 {num(t['profit_factor'])}；"
        f"最佳 {pct(t['best'])}，最差 {pct(t['worst'])}；平均持有 {num(t['avg_bars'], 1)} 根；"
        f"在場時間 {pct(t['exposure'])}；漲跌停順延 {t['deferrals']} 次。",
        f"進場品質（MAE／MFE 相對首次進場：自進場根到出場根的最低價與最高價相對第一次成交價）：MAE 中位數 {pct(t['mae_median'])}；"
        f"MAE ≤ −15% 的交易占 {pct(t['mae_bad'])}。",
    ]
    c = r["concentration"]
    if c:
        share = (
            f"占全部交易淨損益的 {pct(c['share'])}"
            if c["share"] is not None
            else "全部交易淨損益不為正，不計占比"
        )
        out.append(
            f"集中度：最大一筆（{c['largest_entry']} 進場）報酬 {pct(c['largest_ret'])}，{share}；"
            f"其餘 {c['others_n']} 筆複利 {pct(c['others'])}。"
        )
    out += [
        "",
        "依答案鍵的漲跌段（與評分同一個趨勢定義；每段報酬取中位數，不跨段複利）：",
        "| 區段 | 段數 | 交易日 | 在場時間 | 策略每段報酬中位數 | 買進持有每段報酬中位數 |",
        "|---|---|---|---|---|---|",
    ]
    out += [
        f"| {g['name']} | {g['legs']} | {g['bars']} | {pct(g['exposure'])} | "
        f"{pct(g['strategy_median'])} | {pct(g['bh_median'])} |"
        for g in r["regimes"]
    ]
    if f := r.get("full"):
        fm, ft = f["strategy"], f["trades"]
        out += [
            "",
            f"全進全出對照（同一段資料；第一次進場即 100%，出場歸零，持有中的加減碼不計）：總報酬 "
            f"{pct(fm['ret'])}，最大回撤 {pct(fm['mdd'])}，Sharpe {num(fm['sharpe'])}，交易 "
            f"{ft['count']} 筆，勝率 {pct(ft['win_rate'])}，MAE 中位數 {pct(ft['mae_median'])}。",
        ]
    trades = r["trade_list"]
    out += [
        "",
        f"交易明細（共 {len(trades)} 筆，列最近 {min(len(trades), SHOW_TRADES)} 筆；全部見 dashboard 回測頁籤）：",
    ]
    for x in trades[-SHOW_TRADES:]:
        end = "期末未平倉" if x.get("open") else x["exit"]
        out.append(
            f"- {x['entry']} → {end}：報酬 {pct(x['ret'])}，持有 {x['bars']} 根，"
            f"相對首次進場 MAE {pct(x['mae'])}、MFE {pct(x['mfe'])}"
        )
        out += [f"  - {_step_text(s)}" for s in x["steps"]]
    out += ["", f"試驗次數：本策略 {row['trials']}，研究資料夾累計 {row['trials_total']}。"]
    out += [f"注意：{n}" for n in row["notes"]]
    out += _fund_line(row)
    return "\n".join(out)


def _hit(r) -> str:
    """次數／命中／平常／差距 of one rule or the total; undisclosed under 10 signals."""
    if not r["disclosed"]:
        return f"{r['n']}／—／—／—（未滿 {X.MIN_EVENTS} 次，不揭露）"
    return f"{r['n']}／{pct(r['hit_rate'])}／{pct(r['base_rate'])}／{_pp(r['edge'])}"


def _compare_text(rec: dict) -> str:
    kind = "訊號命中（screen）" if rec["kind"] == "screen" else f"回測（{MODE_WORD[rec['mode']]}）"
    out = [
        f"比較：〈{rec['slug']}〉v{rec['version']}（{rec['name']}）・{kind}・{len(rec['rows'])} 檔・"
        "樣本內（樣本外仍只限各股定稿後看一次）"
    ]
    blocks = [("", rec["rows"])]
    if rec["against"]:
        blocks.append((f"對照 {rec['against']['label']}", rec["against"]["rows"]))
    for title, rows in blocks:
        out += ["", title] if title else [""]
        if rec["kind"] == "screen":
            rules = [x["rule"] for x in next((r["rules"] for r in rows if "rules" in r), [])]
            out.append("| 股票 | " + " | ".join(rules + ["合計"]) + " |")
            out.append("|---|" + "---|" * (len(rules) + 1))
            for r in rows:
                if "refused" in r:
                    out.append(f"| {r['symbol']}（{r['name']}） | 拒絕：{r['refused']} |")
                    continue
                cells = [_hit(x) for x in r["rules"]] + [_hit(r["total"])]
                out.append(f"| {r['symbol']}（{r['name']}） | " + " | ".join(cells) + " |")
            out.append("每格為 次數／命中／平常／差距；差距為命中減平常。")
        else:
            out += [
                "| 股票 | 總報酬（策略／買進持有） | 最大回撤（策略／買進持有） | Sharpe（策略／買進持有） "
                "| 交易筆數 | 勝率 | MAE 中位數 | MAE ≤ −15% 比例 | 最大一筆占比 | 順延次數 |",
                "|---|---|---|---|---:|---:|---:|---:|---:|---:|",
            ]
            for r in rows:
                if "refused" in r:
                    out.append(f"| {r['symbol']}（{r['name']}） | 拒絕：{r['refused']} |")
                    continue
                out.append(
                    f"| {r['symbol']}（{r['name']}） | {pct(r['ret'])}／{pct(r['bh_ret'])} "
                    f"| {pct(r['mdd'])}／{pct(r['bh_mdd'])} | {num(r['sharpe'])}／{num(r['bh_sharpe'])} "
                    f"| {r['trades']} | {pct(r['win_rate'])} | {pct(r['mae_median'])} "
                    f"| {pct(r['mae_bad'])} | {pct(r['largest_share'])} | {r['deferrals']} |"
                )
            out.append(
                "費用、暖機與成交規則同單檔回測；不含股利；各股各自以 100 萬本金計，不是投資組合。"
            )
    out += ["", "摘要（工具計算）："] + [f"- {x}" for x in rec["summary"]]
    tried = "；".join(f"〈{s}〉累計 {n} 次" for s, n in rec["trials"].items())
    out.append(
        f"試驗次數：本次新增 {rec['trials_added']} 次（每檔每種比較計一次，重跑相同設定不增加）；"
        f"{tried}；研究資料夾累計 {rec['trials_total']} 次。"
    )
    out.append(
        "dashboard 的比較頁籤列出這張表；點一列即顯示該股與此策略（只讀取已存的結果，不另跑）。"
    )
    return "\n".join(out)


def _spans_of(dates, flags, value) -> str:
    """Consecutive dates where flags == value, as「a～b」pieces."""
    out, i = [], 0
    while i < len(flags):
        if flags[i] != value:
            i += 1
            continue
        j = i
        while j + 1 < len(flags) and flags[j + 1] == value:
            j += 1
        out.append(dates[i] if i == j else f"{dates[i]}～{dates[j]}")
        i = j + 1
    return "、".join(out) or "無"


def _fund_legs(symbol, bars, legs) -> list[str]:
    """Per leg, the latest revenue report visible on its first and on its last day (0.6.0):
    only reports whose visibility day is on or before that day."""
    from vibe import fundamentals as Fd

    try:
        got = Fd.for_symbol(symbol, bars.index, offline=False)
    except Fd.FundError as e:
        return ["", f"基本面：月營收暫時無法取得（{e}）。"]
    if got is None:
        return []
    pos = {d.date().isoformat(): i for i, d in enumerate(bars.index)}

    def seen(day):
        out = []
        for key, text, none in (
            ("rev", Fd.report_text, "尚無已公布的營收"),
            ("q", Fd.qreport_text, "尚無已公布的季財報"),
        ):
            if got[key]:
                items, at = got[key]
                k = at[pos[day]]
                out.append(none if k is None else text(items[k]))
        return "／".join(out)

    out = [
        "",
        "基本面（各段起日與迄日當天已可見的最新月營收與季財報，可見日 = 法定期限後第一個交易日）：",
    ]
    out += [
        f"- 第 {k} 段：起日 {seen(x['start'])}；迄日 {seen(x['end'])}"
        for k, x in enumerate(legs, 1)
    ]
    return out


CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"
