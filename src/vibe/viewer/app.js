// vibe dashboard (0.4.0, direction one): it only shows. One sentence says what is on screen, the
// chart carries the strategy and a score row follows; replay and marks are folded
// away. Every number and sentence comes from the server payload; nothing is recomputed here.
'use strict'
const LC = LightweightCharts
const $ = (s) => document.querySelector(s)
const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim()
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c])
const PHN = { up: '拉升', down: '下跌' }
const DIRN = { up: '看漲事件', down: '看跌事件' }
const GLOSS = {
  base: '平常：同一檔股票任一可評分交易日，之後 20 個交易日中超過 10 天落在同方向漲跌段的比例。命中須明顯高於平常，訊號才有參考價值。',
  ins: '樣本內：用於調整門檻之較早期間資料。',
  oos: '樣本外：調整門檻時不予檢視之最近兩年資料，僅於定稿時計算一次，用以檢驗規則是否僅適用於過去資料。',
  conf: '信心：事件全部條件中成立項目之比例。標示 ★ 之必要條件須全部成立，事件方能成立。信心不是機率。',
  fit: '過度擬合：試驗多組門檻後，表現最佳者可能僅恰好契合過去資料，換一段期間即失效。累計試驗次數愈多，此風險愈高。',
  hind: '後見之明偏誤：檢視完整走勢後所作之標記，傾向挑選事後證實有效之位置。此類標記僅用於比對定義與提出假設，不計入後續報酬與結論。',
  conf_on: '確認日：事件所有必要條件均可判定之交易日。回放與實驗僅自確認日起使用該事件，不使用其後之資訊。',
  poc: 'POC（控制點）：區間內成交量最大之價格格。籌碼分布以每根 K 線之成交量依其最高價至最低價與各價格格之重疊比例分配，屬近似值，並非實際分價成交。',
}
const T = (k, text) => `<button type="button" class="term" data-t="${k}">${text}</button>`

// What to show is decided in the conversation (the show tool writes the view); the page follows.
let V = {}
const qs = () => `symbol=${encodeURIComponent(V.symbol)}&start=${V.start}&end=${V.end}&params=${encodeURIComponent(JSON.stringify(V.params || {}))}`
const layer = (k) => (V.layers || []).includes(k)
const getJSON = (u) => fetch(u, { headers: { 'X-Vibe': '1' } }).then((r) => r.json())
const post = (u, body) => fetch(u, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Vibe': '1' }, body: JSON.stringify(body) }).then((r) => r.json())

let P = null, M = { marks: [], pending: 0 }, t = 0, END = 0
let sel = null, markKind = null, speed = 5, timer = null

// ---------- charts ----------
const opts = () => ({ autoSize: true, layout: { background: { color: 'transparent' }, textColor: css('--muted'), fontSize: 11 },
  grid: { vertLines: { visible: false }, horzLines: { color: css('--rule') } }, rightPriceScale: { borderVisible: false, minimumWidth: 60 },
  timeScale: { borderVisible: false, rightOffset: 6 }, crosshair: { mode: 0 } })
let HOVER = new Map()
let main, band, vol, vline, candle, markersApi, cv, ci, ct, cs, sdS, sdP, cf, yoyS, momS, cm, gmS, opmS, gmMarks, vmaS, instS, overlay, charts = [], edges = [], tracks = [], pocLine = null
let HIDE = new Set(), HL = null, SHAPES = []  // legend groups switched off; the annotation highlighted
function setupCharts() {
  main = LC.createChart($('#main-chart'), opts())
  band = main.addSeries(LC.HistogramSeries, { priceScaleId: 'band', priceLineVisible: false, lastValueVisible: false })
  main.priceScale('band').applyOptions({ scaleMargins: { top: 0, bottom: 0 }, visible: false })
  vol = main.addSeries(LC.HistogramSeries, { priceScaleId: 'vol', priceLineVisible: false, lastValueVisible: false, priceFormat: { type: 'volume' } })
  vline = main.addSeries(LC.LineSeries, { priceScaleId: 'vol', lineStyle: 2, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false })
  main.priceScale('vol').applyOptions({ scaleMargins: { top: 0.8, bottom: 0 }, visible: false })
  candle = main.addSeries(LC.CandlestickSeries, { priceLineVisible: false, lastValueVisible: false })
  markersApi = LC.createSeriesMarkers(candle, [])
  // Point markers and annotations are drawn here, in pixels: small shapes, no text on the chart.
  overlay = { req: () => {}, attached({ requestUpdate }) { this.req = requestUpdate }, detached() {}, updateAllViews() {},
    paneViews: () => [{ zOrder: () => 'top', renderer: () => ({ draw: (tg) => tg.useMediaCoordinateSpace(({ context }) => drawOverlay(context)) }) }] }
  candle.attachPrimitive(overlay)
  cv = LC.createChart($('#c-vma'), opts()); ci = LC.createChart($('#c-inst'), opts())
  ct = LC.createChart($('#c-tracks'), { ...opts(), layout: { ...opts().layout, attributionLogo: false, textColor: 'transparent' }, rightPriceScale: { visible: true, borderVisible: false, minimumWidth: 60 }, timeScale: { visible: false, rightOffset: 6 }, grid: { vertLines: { visible: false }, horzLines: { visible: false } }, handleScroll: false, handleScale: false })
  vmaS = cv.addSeries(LC.HistogramSeries, { priceLineVisible: false })
  vmaS.createPriceLine({ price: 1.5, lineStyle: 2, lineWidth: 1, axisLabelVisible: true, title: '1.5 倍' })
  instS = ci.addSeries(LC.AreaSeries, { lineWidth: 2, priceLineVisible: false })
  cs = LC.createChart($('#c-sd'), { ...opts(), layout: { ...opts().layout, attributionLogo: false }, timeScale: { visible: false, rightOffset: 6 }, handleScroll: false, handleScale: false })
  // ponytail: axis labels of the volatility pane; its values come from the payload
  const pf = { type: 'custom', formatter: (v) => v.toFixed(1) + '%' }
  sdS = cs.addSeries(LC.LineSeries, { lineWidth: 1, priceLineVisible: false, lastValueVisible: false, priceFormat: pf })
  sdP = cs.addSeries(LC.LineSeries, { lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, priceFormat: pf })
  // 0.6.0: the revenue and margin panes; they follow the price chart one way, as the volatility pane does
  const pane = (sel) => LC.createChart($(sel), { ...opts(), layout: { ...opts().layout, attributionLogo: false }, timeScale: { visible: false, rightOffset: 6 }, handleScroll: false, handleScale: false })
  cf = pane('#c-fund'); cm = pane('#c-margin')
  yoyS = cf.addSeries(LC.HistogramSeries, { priceLineVisible: false, lastValueVisible: false, priceFormat: pf })
  momS = cf.addSeries(LC.LineSeries, { lineWidth: 1, lineType: 1, priceLineVisible: false, lastValueVisible: false, priceFormat: pf })
  gmS = cm.addSeries(LC.LineSeries, { lineWidth: 2, lineType: 1, priceLineVisible: false, lastValueVisible: false, priceFormat: pf })
  opmS = cm.addSeries(LC.LineSeries, { lineWidth: 1, lineType: 1, priceLineVisible: false, lastValueVisible: false, priceFormat: pf })
  gmMarks = LC.createSeriesMarkers(gmS, [])
  // hover on either pane: the revenue report and the quarter visible on that bar (never one
  // published after the replay bar)
  ;[[cf, '#fund-tip', '#fund-rev'], [cm, '#margin-tip', '#fund-q']].forEach(([c, tipSel, boxSel]) => c.subscribeCrosshairMove((p) => {
    const box = $(tipSel), i = p.logical == null ? null : Math.round(p.logical), F = P && P.fund
    const lines = F && i != null && i >= 0 && i <= t ? ['rev', 'q'].map((key) => { const G = F[key], k = G ? G.at[i] : null; return k == null ? null : G.items[k].text }).filter(Boolean) : []
    box.hidden = !lines.length || !p.point
    if (box.hidden) return
    box.textContent = lines.join('\n')
    box.style.left = Math.min(p.point.x + 14, $(boxSel).clientWidth - box.offsetWidth - 8) + 'px'; box.style.top = Math.max(0, p.point.y - 30) + 'px'
  }))
  charts = [main, cv, ci]
  // The marker tracks follow the main chart one way: their own resize never moves the others.
  // Same plot width as the price chart: the tracks reserve a blank price scale of its width.
  main.timeScale().subscribeVisibleLogicalRangeChange((r) => { if (!r) return; const w = main.priceScale('right').width(); [ct, cs, cf, cm].forEach((c) => { c.applyOptions({ rightPriceScale: { minimumWidth: w } }); c.timeScale().setVisibleLogicalRange(r) }) })
  let lock = false
  charts.forEach((c) => c.timeScale().subscribeVisibleLogicalRangeChange((r) => { if (lock || !r) return; lock = true; charts.forEach((o) => o !== c && o.timeScale().setVisibleLogicalRange(r)); lock = false }))
  main.timeScale().subscribeVisibleLogicalRangeChange(redrawProfile)
  main.subscribeCrosshairMove((p) => {
    const i = p.logical == null ? null : Math.round(p.logical), a = i == null ? null : noteAt(i)
    if ((a ? a.n : null) !== HL) highlight(a ? a.n : null)
    const box = $('#hover'), names = p.time && HOVER.get(p.time)
    box.hidden = !names || !p.point
    if (box.hidden) return
    box.textContent = `${p.time}：${names.join('、')}`
    box.style.left = Math.min(p.point.x + 14, $('#plot').clientWidth - box.offsetWidth - 8) + 'px'; box.style.top = Math.max(8, p.point.y - 34) + 'px'
  })
  new ResizeObserver(redrawProfile).observe($('#prof'))
  main.subscribeClick((p) => {
    if (p.logical == null) return
    const a = noteAt(Math.round(p.logical))
    if (a) { highlight(a.n, true); return }
    const i = Math.max(0, Math.min(t, Math.round(p.logical)))
    let best = null, dist = 3
    known().forEach((e) => { const d = Math.abs(e.i - i); if (d < dist) { dist = d; best = e } })
    pick(i, false, best)
  })
}
function rangeLines() {
  edges.forEach((s) => main.removeSeries(s)); edges = []
  P.ranges.forEach((r) => { r.sTop = edgeSeries(); r.sBot = edgeSeries() })
}
const edgeSeries = () => { const s = main.addSeries(LC.LineSeries, { lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }); edges.push(s); return s }
// Wyckoff events are drawn (and carry their cards) only when the strategy on screen uses them.
const known = () => (P.strategy && P.strategy.wyckoff ? P.events.filter((e) => e.ci <= t) : [])
// Band markers: one thin track per group under the price chart, never over the candles.
function trackLines() {
  tracks.forEach((s) => ct.removeSeries(s)); tracks = []
  const bands = (P.strategy.markers || []).filter((m) => m.style === 'band')
  $('#tracks').hidden = !bands.length
  $('#c-tracks').style.height = bands.length * 18 + 'px'
  $('#tlabels').innerHTML = bands.map((m) => `<li><i style="background:${esc(m.color)}"></i>${esc(m.name)}</li>`).join('')
  bands.forEach((m, k) => {
    const s = ct.addSeries(LC.HistogramSeries, { priceScaleId: 'k' + k, priceLineVisible: false, lastValueVisible: false, color: m.color })
    const h = 1 / bands.length
    ct.priceScale('k' + k).applyOptions({ scaleMargins: { top: k * h + 0.15 * h, bottom: 1 - (k + 1) * h + 0.15 * h }, visible: false })
    s.group = m; tracks.push(s)
  })
}

// ---------- volume profile (own vertical scale; the POC line ties it to the chart) ----------
function profTarget() {
  if (sel && sel.e && sel.e.profile) return { p: sel.e.profile, cap: `<b>籌碼分布</b>：${esc(sel.e.profile.caption_head)}。紅色為 ${T('poc', 'POC')}，淺色為成交稀疏之價格格。` }
  const p = P.profiles[t]
  return p ? { p, cap: `<b>籌碼分布</b>：${esc(p.caption_head)}。紅色為 ${T('poc', 'POC')}，淺色為成交稀疏之價格格。` } : { p: null, cap: '<b>籌碼分布</b>：目前不在區間內。' }
}
function drawProfile() {
  const cvs = $('#prof-cv'), box = $('#prof'), dpr = devicePixelRatio || 1, W = box.clientWidth, H = box.clientHeight
  cvs.width = W * dpr; cvs.height = H * dpr
  const g = cvs.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H)
  const tgt = profTarget()
  $('#prof-cap').innerHTML = tgt ? tgt.cap : ''
  if (pocLine) { candle.removePriceLine(pocLine); pocLine = null }
  if (!tgt || !tgt.p || !layer('ranges')) return  // the panel and its POC line belong to the ranges layer
  const p = tgt.p, mx = Math.max(...p.rows), step = (p.hi - p.lo) / 20
  const top0 = 30, bot0 = H - 34, rh = (bot0 - top0) / 20, axis = 52, bw = W - axis - 10
  g.font = '600 13px system-ui, sans-serif'; g.fillStyle = css('--fg'); g.fillText('籌碼分布（區間）', 6, 18)
  g.font = '11px ui-monospace, monospace'
  p.rows.forEach((v, r) => {
    const top = bot0 - (r + 1) * rh + 1, h = Math.max(2, rh - 2)
    g.fillStyle = css('--rule'); g.globalAlpha = 0.45; g.fillRect(axis, top, bw, h); g.globalAlpha = 1
    g.fillStyle = r === p.poc ? css('--poc') : p.thin[r] ? css('--lvn') : css('--prof')
    g.fillRect(axis, top, Math.max(2, (bw * v) / mx), h)
    // ponytail: axis labels are the only numbers drawn here; they label the canvas axis like a chart scale
    if (r % 5 === 0 || r === p.poc) { g.fillStyle = r === p.poc ? css('--poc') : css('--muted'); g.fillText((p.lo + (r + 0.5) * step).toFixed(1), 4, top + h / 2 + 4) }
    if (r === p.poc) { g.strokeStyle = css('--poc'); g.lineWidth = 2; g.strokeRect(axis - 1, top - 1, bw + 2, h + 2) }
  })
  g.font = '700 13px system-ui, sans-serif'; g.fillStyle = css('--poc'); g.fillText(p.caption, 6, H - 12)
  pocLine = candle.createPriceLine({ price: p.poc_price, color: css('--poc'), lineStyle: 0, lineWidth: 2, axisLabelVisible: true, title: 'POC' })
}
let raf = 0
const redrawProfile = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(() => requestAnimationFrame(drawProfile)) }

// ---------- render ----------
function render() {
  const up = css('--up'), dn = css('--down'), mu = css('--muted'), D = P.dates.slice(0, t + 1)
  charts.forEach((c) => c.applyOptions({ layout: { textColor: mu }, grid: { horzLines: { color: css('--rule') } } }))
  candle.applyOptions({ upColor: up, downColor: dn, wickUpColor: up, wickDownColor: dn, borderVisible: false })
  candle.setData(D.map((d, i) => ({ time: d, open: P.open[i], high: P.high[i], low: P.low[i], close: P.close[i] })))
  vol.setData(D.map((d, i) => ({ time: d, value: P.volume[i], color: (P.close[i] >= P.open[i] ? up : dn) + '55' })))
  vline.applyOptions({ color: mu })
  vline.setData(D.map((d, i) => (P.vol15[i] == null ? { time: d } : { time: d, value: P.vol15[i] })))
  const bandOn = !!(P.strategy && P.strategy.band)  // an empty start: candles only
  band.setData(D.map((d, i) => (!bandOn || P.states[i] === 'none' ? { time: d } : { time: d, value: 1, color: css(`--ph-${P.states[i]}`) })))
  P.ranges.forEach((r) => {
    const show = layer('ranges') && r.start_i <= t, stop = r.closed_i == null || r.closed_i > t ? t : r.end_i, dash = r.invalid_i != null && r.invalid_i <= t
    const line = (s, y, yi) => { s.applyOptions({ color: mu, lineStyle: dash ? 2 : 0 }); s.setData(show && y != null && yi != null && yi <= t ? P.dates.slice(r.start_i, stop + 1).map((d) => ({ time: d, value: y })) : []) }
    line(r.sTop, r.top, r.top_i); line(r.sBot, r.bottom, r.bottom_i)
  })
  tracks.forEach((s) => { const on = new Set(); if (!HIDE.has(s.group.name)) s.group.runs.forEach(([a, b]) => { for (let i = a; i <= b; i++) on.add(i) }); s.setData(D.map((d, i) => (on.has(i) ? { time: d, value: 1 } : { time: d }))) })
  vmaS.setData(D.map((d, i) => (P.vol_ratio[i] == null ? { time: d } : { time: d, value: P.vol_ratio[i], color: P.vol_ratio[i] >= 1.5 ? css('--accent') : css('--rule') })))
  sdS.applyOptions({ color: mu }); sdP.applyOptions({ color: css('--warn') }); cs.applyOptions({ layout: { textColor: mu }, grid: { horzLines: { color: css('--rule') } } })
  sdS.setData(D.map((d, i) => (P.sd20[i] == null ? { time: d } : { time: d, value: P.sd20[i] })))
  sdP.setData(D.map((d, i) => (P.sd20_p95[i] == null ? { time: d } : { time: d, value: P.sd20_p95[i] })))
  fundPane(D)
  instS.applyOptions({ lineColor: css('--ph-acc-solid'), topColor: css('--ph-acc'), bottomColor: 'rgba(0,0,0,0)' })
  instS.setData(P.inst ? D.map((d, i) => (P.inst[i] == null ? { time: d } : { time: d, value: P.inst[i] })) : [])
  $('#inst-lbl').textContent = P.inst_reason || '三大法人累積買賣超（張）'
  $('#detail').hidden = !layer('chips'); $('#plot').classList.toggle('noprof', !layer('ranges')); $('#prof-cap').hidden = !layer('ranges')
  markers(); header(); redrawProfile()
  $('#r-t').max = END; $('#r-t').value = t
  $('#r-now').textContent = `${P.dates[t]}（第 ${t + 1}／${END + 1} 根）`
  const SP = P.strategy || {}
  $('#legend').innerHTML = (SP.band ? ['up', 'down'].map((k) => `<span><i style="background:var(--ph-${k}-solid);opacity:.45"></i>${PHN[k]}</span>`).join('') +
    `<span>色帶：${esc(SP.band)}；未判定方向不上色</span>` : '') +
    (SP.signals && SP.signals.length ? `<button type="button" class="lg" data-g="__signals" aria-pressed="${!HIDE.has('__signals')}"><i style="background:var(--up)"></i>看漲訊號、<i style="background:var(--down)"></i>看跌訊號</button>` : '') +
    (SP.markers || []).map((m) => `<button type="button" class="lg" data-g="${esc(m.name)}" aria-pressed="${!HIDE.has(m.name)}"><i style="background:${esc(m.color)}"></i>${esc(m.name)}（${m.style === 'band' ? '帶' : '點'}）：全期 ${m.style === 'band' ? `${m.bars} 根、${m.count} 段` : `${m.count} 次`}</button>`).join('') +
    (layer('ranges') ? '<span><i class="line"></i>交易區間</span><span><i class="dash"></i>已失效之區間</span>' : '') + (layer('review') && (P.review || []).length ? '<span><i style="background:var(--review)"></i>審查層：已驗證（單根條件）↑、衝突與無法驗證■（不覆蓋程式判定）</span>' : '') + (layer('ranges') && (P.premise_exits || []).length ? '<span><i class="dash"></i>前提失效（未經派發／吸籌事件；非事件，不計入命中率）</span>' : '') + '<span>量柱虛線＝前 20 日均量的 1.5 倍</span><span><i style="background:var(--mark)"></i>使用者標記</span>'
  $('#legend').querySelectorAll('[data-g]').forEach((b) => (b.onclick = () => { const g = b.dataset.g; HIDE.has(g) ? HIDE.delete(g) : HIDE.add(g); render() }))
}
// The revenue pane and the 最新財報 strip, cut at the replay bar: a report shows from the bar it
// became visible on, so nothing published after the replay date appears.
function fundPane(D) {
  const F = P.fund, R = F && F.rev, Q = F && F.q
  $('#fund').hidden = !F; $('#fund-rev').hidden = !R; $('#fund-q').hidden = !Q
  if (!F) return
  const mu = css('--muted'), held = (G, key) => (d, i) => { const k = G.at[i], v = k == null ? null : G.items[k][key]; return v == null ? { time: d } : { time: d, value: v } }
  ;[cf, cm].forEach((c) => c.applyOptions({ layout: { textColor: mu }, grid: { horzLines: { color: css('--rule') } } }))
  if (R) {
    const byI = new Map(R.items.map((x) => [x.i, x])), up = css('--up'), dn = css('--down')
    momS.applyOptions({ color: mu })
    yoyS.setData(D.map((d, i) => { const x = byI.get(i); return x && x.yoy != null ? { time: d, value: x.yoy, color: x.yoy >= 0 ? up : dn } : { time: d } }))
    momS.setData(D.map(held(R, 'mom')))
  }
  if (Q) {
    gmS.applyOptions({ color: css('--fg') }); opmS.applyOptions({ color: mu })
    gmS.setData(D.map(held(Q, 'gm'))); opmS.setData(D.map(held(Q, 'opm')))
    gmMarks.setMarkers(Q.items.filter((x) => x.i <= t && x.gm != null).map((x) => ({ time: P.dates[x.i], position: 'inBar', shape: 'circle', color: css('--fg'), size: 0.5 })))
  }
  const line = (G, none) => { if (!G) return null; const k = G.at[t]; return k == null ? none : G.items[k].text }
  $('#fund-strip').innerHTML = `<b>最新財報（截至 ${esc(P.dates[t])}）</b>` + [line(R, '此日以前尚無公布的營收'), line(Q, '此日以前尚無公布的季財報')].filter(Boolean).map((x) => `<span>${esc(x)}</span>`).join('')
}
function markers() {
  const flash = (e) => t - e.ci >= 0 && t - e.ci < 4 && t < END
  const below = (e) => e.phase === 'acc' && e.code !== 'AR' || e.phase === 'down' || e.code === 'AR_D'
  const SP = P.strategy || {}
  // Only annotate numbers are written on the chart (0.4.4); every name or state is on hover.
  HOVER = new Map()
  const add = (i, s) => i <= t && HOVER.set(P.dates[i], [...(HOVER.get(P.dates[i]) || []), s])
  const ev = known().map((e, n) => { add(e.i, `${n + 1}. ${e.name}`); return { time: e.date, position: below(e) ? 'belowBar' : 'aboveBar', shape: 'circle',
    color: flash(e) ? css('--flash') : css(`--ph-${e.phase}-solid`), size: (sel && sel.e === e) || flash(e) ? 2 : 1 } })
  const sg = (HIDE.has('__signals') || SP.wyckoff ? [] : SP.signals || []).filter((x) => x.i <= t)
  sg.forEach((x) => add(x.i, `${x.rule}（${x.dir === 'down' ? '看跌' : '看漲'}）`))
  pointGroups().forEach((m) => m.points.forEach((i) => add(i, m.name)))
  // The other layers, each its own small shape in the overlay (drawOverlay): {i, shape, up, color}.
  SHAPES = []
  const put = (i, shape, up, color, tip) => { if (i == null || i > t) return; SHAPES.push({ i, shape, up, color }); add(i, tip) }
  if (layer('ranges')) {
    P.ranges.forEach((r) => r.invalid_i != null && put(r.invalid_i, 'cross', true, css('--muted'), '交易區間失效'))
    // A trend state ended without a climax event (premise exit, an option): not an event.
    ;(P.premise_exits || []).forEach((x) => put(x.i, 'diamond-o', x.to === 'down', css('--muted'), '前提失效（不是事件）'))
  }
  // The review layer, beside the program's labels (never merged): an item shows from its review point.
  if (layer('review')) (P.review || []).filter((x) => x.asof_i <= t).forEach((x) => (x.anchor_i != null
    ? put(x.anchor_i, 'tri-o', false, css('--review'), `${x.code}（審查：已驗證）`)
    : put(x.band[1], 'diamond', true, x.class.startsWith('衝突') ? css('--bad') : css('--warn'), `${x.code}（審查：${x.class.startsWith('衝突') ? '衝突' : '無法驗證'}）`)))
  const KIND = { is: '標記為事件', is_not: '標記為誤判', action: '標記交易意圖' }
  visibleMarks().forEach((m) => put(m.i, 'ring', true, css('--mark'), `使用者標記：${KIND[m.kind] || m.kind}`))
  const dots = sg.map((x) => ({ time: P.dates[x.i], position: x.dir === 'down' ? 'aboveBar' : 'belowBar', shape: 'circle', color: css(x.dir === 'down' ? '--down' : '--up') }))
  markersApi.setMarkers([...dots, ...ev].sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0)))
  overlay.req()
}
const pointGroups = () => ((P.strategy || {}).markers || []).filter((m) => m.style === 'point' && !HIDE.has(m.name))
const noteAt = (i) => (P.notes || []).find((a) => a.i != null && a.i <= t && (a.j == null ? a.i === i : a.i <= i && i <= a.j))
// The overlay: point markers as 3px circles, or a triangle under the low (bullish) / over the
// high (bearish); annotations as numbered callouts, a thin bracket over a range.
function drawOverlay(g) {
  if (!P) return
  const ts = main.timeScale(), X = (i) => ts.logicalToCoordinate(i), Y = (v) => candle.priceToCoordinate(v)
  pointGroups().forEach((m, k) => {
    g.fillStyle = m.color
    m.points.forEach((i) => {
      const x = X(i); if (i > t || x == null) return
      const off = 7 + 7 * k
      g.beginPath()
      if (m.dir === 'up') { const y = Y(P.low[i]) + off; g.moveTo(x, y - 4); g.lineTo(x + 4, y + 3); g.lineTo(x - 4, y + 3) }
      else if (m.dir === 'down') { const y = Y(P.high[i]) - off; g.moveTo(x, y + 4); g.lineTo(x + 4, y - 3); g.lineTo(x - 4, y - 3) }
      else g.arc(x, Y(P.high[i]) - off, 3, 0, 2 * Math.PI)
      g.fill()
    })
  })
  // Layer shapes: × range invalidated, ◇ premise exit, △ review verified, ◆ review conflict or
  // unverifiable, ○ user mark; stacked above the high (up) or below the low.
  const stack = new Map()
  SHAPES.forEach((m) => {
    const x = X(m.i); if (x == null) return
    const k = `${m.i}${m.up}`, n = stack.get(k) || 0; stack.set(k, n + 1)
    const y = m.up ? Y(P.high[m.i]) - 34 - 9 * n : Y(P.low[m.i]) + 34 + 9 * n
    g.strokeStyle = g.fillStyle = m.color; g.lineWidth = 1.5; g.beginPath()
    if (m.shape === 'cross') { g.moveTo(x - 3, y - 3); g.lineTo(x + 3, y + 3); g.moveTo(x + 3, y - 3); g.lineTo(x - 3, y + 3); g.stroke(); return }
    if (m.shape === 'ring') { g.arc(x, y, 3.5, 0, 2 * Math.PI); g.stroke(); return }
    if (m.shape === 'tri-o') { g.moveTo(x, y - 4); g.lineTo(x + 4, y + 3); g.lineTo(x - 4, y + 3); g.closePath(); g.stroke(); return }
    g.moveTo(x, y - 4); g.lineTo(x + 4, y); g.lineTo(x, y + 4); g.lineTo(x - 4, y); g.closePath()
    m.shape === 'diamond' ? g.fill() : g.stroke()
  })
  g.font = '700 10px system-ui, sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle'
  ;(P.notes || []).forEach((a) => {
    if (a.i == null || a.i > t) return
    const j = a.j == null ? a.i : Math.min(a.j, t), x0 = X(a.i), x1 = X(j)
    if (x0 == null || x1 == null) return
    let top = Infinity
    for (let i = a.i; i <= j; i++) top = Math.min(top, Y(P.high[i]))
    const on = a.n === HL, col = on ? css('--flash') : css('--accent'), y = top - 26
    g.strokeStyle = col; g.lineWidth = on ? 2 : 1
    if (a.j != null) { g.beginPath(); g.moveTo(x0, y + 12); g.lineTo(x0, y + 8); g.lineTo(x1, y + 8); g.lineTo(x1, y + 12); g.stroke() }
    const cx = (x0 + x1) / 2
    g.beginPath(); g.arc(cx, y, on ? 9 : 8, 0, 2 * Math.PI); g.fillStyle = col; g.fill()
    g.fillStyle = css('--surface') || '#fff'; g.fillText(String(a.n), cx, y + 0.5)
  })
}
function notesList() {
  const ns = P.notes || []
  $('#notes').hidden = !ns.length
  $('#notes-list').innerHTML = ns.map((a) => `<li data-n="${a.n}" class="${a.n === HL ? 'on' : ''}"><span class="n">${a.n}</span><span class="w">${esc(a.when)}</span><span><b>${esc(a.title)}</b>${a.note ? '：' + esc(a.note) : ''}${a.i == null ? '（不在目前顯示的期間）' : ''}</span></li>`).join('')
  $('#notes-list').querySelectorAll('li').forEach((li) => {
    li.onmouseenter = () => highlight(+li.dataset.n)
    li.onmouseleave = () => highlight(null)
    li.onclick = () => highlight(+li.dataset.n, true)
  })
}
function highlight(n, go = false) {
  HL = n
  document.querySelectorAll('#notes-list li').forEach((li) => li.classList.toggle('on', +li.dataset.n === n))
  const a = (P.notes || []).find((x) => x.n === n)
  if (go && a && a.i != null) zoom(a.i)
  overlay.req()
}
function header() {
  const SP = P.strategy || {}
  $('#status').textContent = SP.header || P.label
  $('#sub').textContent = SP.band ? P.status[t] : ''
  $('#pending').innerHTML = M.pending ? `${M.pending} 個使用者標記尚未討論 <small>於對話中送出下一則訊息時，將自動帶給 Claude。</small>` : ''
  $('#pending').hidden = !M.pending
}
function scoreRow() {
  const SP = P.strategy || {}
  $('#hits').hidden = SP.kind !== 'signal'
  if (!SP.kind) { $('#score').innerHTML = `<p class="empty">還沒有套用策略。${esc(SP.say)}</p>`; return }
  const sc = SP.score
  $('#score').innerHTML = sc.cells.map((c) => `<span class="cell"><span class="big">${esc(c.big)}</span><span class="k">${esc(c.label)}</span></span>`).join('') +
    `<span class="pill ${sc.tone}">${esc(sc.badge)}</span><span class="k">${esc(sc.trials)}</span>` +
    (SP.split ? `<span class="k">${esc(SP.split)}</span>` : '') + (sc.luck ? `<p class="luck">${esc(sc.luck)}</p>` : '')
}
function stratBox() {
  const SP = P.strategy || {}
  $('#strat').hidden = !SP.kind
  if (!SP.kind) return
  $('#strat').innerHTML = `<h3>${esc(SP.header)}</h3>` + (SP.intent ? `<p class="intent">意圖：${esc(SP.intent)}</p>` : '') +
    '<table class="rules"><tbody>' + SP.rule_rows.map((r) => `<tr><td class="g">${esc(r.group)}</td><td class="nm">${esc(r.name)}</td><td class="tg">${esc(r.tag)}</td><td class="f">${esc(r.formula)}</td></tr>`).join('') + '</tbody></table>' +
    `<details class="raw"><summary>原始 JSON</summary><pre>${esc(SP.rules)}</pre></details><table><thead><tr><th>版本</th><th>變更</th></tr></thead><tbody>` +
    SP.versions.map((x) => `<tr class="${x.v === SP.version ? 'on' : ''}"><td class="n">v${x.v}</td><td>${esc(x.note)}</td></tr>`).join('') + '</tbody></table>'
}
// ---------- 回測 tab (0.5.0): strings come formatted from the server ----------
let ceq, cdd
function backtestTab() {
  const B = P.backtest && !P.backtest.none ? P.backtest : null
  $('#bt').hidden = !!B; $('#bt-body').hidden = !B
  $('#bt').querySelector('.empty').textContent = (P.backtest && P.backtest.none) || '尚未回測。在 CLI 說「跑回測」。'
  if (!B) return
  $('#bt-title').textContent = B.title
  $('#bt-badges').innerHTML = B.badges.map((x) => `<span class="pill warn">${esc(x)}</span>`).join(' ')
  $('#bt-warm').hidden = !B.warm; $('#bt-warm').textContent = B.warm || ''
  $('#bt-full').hidden = !B.full; $('#bt-full').textContent = B.full || ''
  $('#bt-cells').innerHTML = B.cells.map((c) => `<div class="cell"><span class="k">${esc(c.k)}</span><span class="v">${esc(c.s)}</span><span class="b">買進持有 ${esc(c.b)}</span></div>`).join('')
  $('#bt-insight').textContent = B.insight || '沒有交易。'
  $('#bt-mae').textContent = B.mae
  $('#bt-reg').innerHTML = B.regimes.map((r) => `<tr>${r.map((x, k) => `<td class="${k ? 'n' : ''}">${esc(x)}</td>`).join('')}</tr>`).join('')
  $('#bt-trades').innerHTML = B.trades.map((x, k) => `<tr class="${x.big ? 'big' : ''}" data-k="${k}">${x.cells.map((c, j) => `<td class="${j < 2 ? '' : j === 2 ? (x.up ? 'n up' : 'n dn') : 'n'}">${esc(c)}</td>`).join('')}</tr><tr class="steps" hidden><td colspan="6"><ul>${x.steps.map((s) => `<li>${esc(s)}</li>`).join('')}</ul></td></tr>`).join('')
  $('#bt-trades').querySelectorAll('tr[data-k]').forEach((tr) => (tr.onclick = () => { tr.nextElementSibling.hidden = !tr.nextElementSibling.hidden }))
  if (!ceq) {
    ceq = LC.createChart($('#c-eq'), opts()); cdd = LC.createChart($('#c-dd'), opts())
    const whole = { type: 'price', precision: 0, minMove: 1 }
    ceq.s = ceq.addSeries(LC.LineSeries, { lineWidth: 2, priceLineVisible: false, lastValueVisible: false, priceFormat: whole })
    ceq.b = ceq.addSeries(LC.LineSeries, { lineWidth: 1, priceLineVisible: false, lastValueVisible: false, priceFormat: whole })
    cdd.s = cdd.addSeries(LC.LineSeries, { lineWidth: 1, priceLineVisible: false, lastValueVisible: false, priceFormat: { type: 'percent' } })
    cdd.b = cdd.addSeries(LC.LineSeries, { lineWidth: 1, priceLineVisible: false, lastValueVisible: false, priceFormat: { type: 'percent' } })
    let lock = false
    ;[ceq, cdd].forEach((c, k, all) => c.timeScale().subscribeVisibleLogicalRangeChange((r) => { if (lock || !r) return; lock = true; all[1 - k].timeScale().setVisibleLogicalRange(r); lock = false }))
  }
  const pts = (ys) => B.dates.map((d, i) => ({ time: d, value: ys[i] }))
  ceq.s.applyOptions({ color: css('--accent') }); ceq.b.applyOptions({ color: css('--muted') })
  cdd.s.applyOptions({ color: css('--bad') }); cdd.b.applyOptions({ color: css('--muted') })
  ceq.s.setData(pts(B.equity)); ceq.b.setData(pts(B.bh)); cdd.s.setData(pts(B.dd)); cdd.b.setData(pts(B.bh_dd))
  ceq.timeScale().fitContent(); cdd.timeScale().fitContent()
}

// ---------- event card ----------
const zoom = (i, span = 40) => main.timeScale().setVisibleLogicalRange({ from: Math.max(0, i - span), to: Math.min(t + 6, i + span) })
function pick(i, doZoom = true, e = known().find((x) => x.i === i)) {
  sel = { i, e }; markKind = null
  if (doZoom) zoom(i)
  markers(); card(); redrawProfile()
}
function card() {
  const box = $('#card'), i = sel ? sel.i : t, e = sel && sel.e
  let html
  if (e) {
    const evs = known(), j = evs.indexOf(e)
    html = `<div class="meta"><span>${DIRN[e.dir] || '不計方向的事件'} · 確認時：${esc(e.phase_at)} · 第 ${j + 1}／${evs.length} 個已確認事件</span><span class="nav2"><button type="button" data-go="-1" aria-label="上一個事件">‹</button><button type="button" data-go="1" aria-label="下一個事件">›</button></span></div>
      <h2>${esc(e.name)}<small>${e.date}${e.ci !== e.i ? `　${T('conf_on', '確認日')} ${e.confirmed_on}` : ''}</small></h2>
      <p class="say">${esc(e.say)}</p>
      <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center"><span class="tip">${T('conf', '信心')} ${esc(e.confidence)}</span></div>
      <details class="basis"><summary>檢視依據</summary>
        <blockquote>${esc(e.quote)}<cite>影片 ${esc(e.at)}</cite></blockquote>
        <table><tr><th>條件</th><th class="n">實際值</th><th class="n">門檻</th><th></th></tr>${e.rows.map((x) => `<tr><td>${x.required ? '<span class="req">★</span>' : ''}${esc(x.label)}</td><td class="n">${esc(x.value)}</td><td class="n">${esc(x.threshold)}</td><td class="${x.ok ? 'ok-t' : 'bad-t'}">${x.ok ? '✓' : '✗'}</td></tr>`).join('')}</table>
        <p class="tip" style="margin-top:6px">★ 為必要條件；其餘為輔助條件，計入信心。</p>
      </details>`
  } else {
    html = `<div class="meta"><span>${PHN[P.states[i]] ? PHN[P.states[i]] + '階段' : '未判定方向'}</span></div><h2>${P.dates[i]}</h2><p class="say">此交易日未判定為任何事件。</p>`
  }
  const options = markKind === 'action' ? [['buy', '買進'], ['sell', '賣出']] : P.codes.map((c) => [c.code, c.name])
  html += `<div class="markbox"><h3>標記此交易日</h3>
    <div class="mbtns" role="group" aria-label="標記此交易日">
      <button type="button" data-m="is" aria-pressed="${markKind === 'is'}">標記為事件</button>
      <button type="button" data-m="is_not" aria-pressed="${markKind === 'is_not'}">標記為誤判</button>
      <button type="button" data-m="action" aria-pressed="${markKind === 'action'}">標記交易意圖</button>
    </div>
    ${markKind ? `<form class="mform" id="mform">
      <label>${markKind === 'action' ? '交易意圖' : '事件'}<select id="mwhat">${options.map(([v, n]) => `<option value="${v}" ${e && v === e.code ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select></label>
      <label>原話（選填）<textarea id="mquote" placeholder="例如：此處量能尚未充分萎縮，不應判定為二次測試。"></textarea></label>
      <div class="row"><button type="button" class="btn" id="mcancel">取消</button><button type="submit" class="btn primary">加入標記</button></div>
      <p class="err" id="merr" hidden></p>
    </form>` : ''}
    <p class="tip">亦可於對話中以文字說明，由 Claude 轉為標記。標記一律視為事後判斷，不作為預測力的證據。</p></div>`
  box.innerHTML = html
  box.querySelectorAll('[data-go]').forEach((b) => (b.onclick = () => { const evs = known(), k = evs.indexOf(e) + +b.dataset.go; if (evs[k]) pick(evs[k].i, true, evs[k]) }))
  box.querySelectorAll('[data-m]').forEach((b) => (b.onclick = () => { markKind = markKind === b.dataset.m ? null : b.dataset.m; card(); $('#mwhat')?.focus() }))
  const f = $('#mform')
  if (f) {
    f.onsubmit = async (ev) => {
      ev.preventDefault()
      const body = { symbol: V.symbol, date: P.dates[i], kind: markKind, label: $('#mwhat').value, quote: $('#mquote').value.trim() }
      const r = await post('/api/marks', body)
      if (r.error) { $('#merr').textContent = r.error; $('#merr').hidden = false; return }
      markKind = null; await loadMarks(); markers(); header(); card()
    }
    $('#mcancel').onclick = () => { markKind = null; card() }
  }
}

// ---------- marks ----------
const visibleMarks = () => M.marks.filter((m) => m.i <= t)
async function loadMarks() { M = await getJSON(`/api/marks?${qs()}`); marksList() }
function marksList() {
  const li = (m) => `<li class="g"><button type="button" data-i="${m.i}"><span><span class="k">${esc(m.title)}</span><span class="mono">${m.date}</span><span class="st ${m.pending ? 'p' : 'd'}">${m.pending ? '尚未討論' : '已討論'}</span></span>
    ${m.note ? `<span class="out">${esc(m.note)}</span>` : ''}<span class="q">「${esc(m.quote)}」</span>${m.outcome ? `<span class="out">處理結果：${esc(m.outcome)}</span>` : ''}</button></li>`
  const vis = visibleMarks()
  $('#marks-note').textContent = t < END ? `回放中僅列出 ${P.dates[t]} 以前之標記。` : ''
  $('#marks-g').innerHTML = vis.map(li).join('') || '<li class="empty">尚無標記。</li>'
  document.querySelectorAll('.marks li button').forEach((x) => (x.onclick = () => { if (+x.dataset.i <= t) pick(+x.dataset.i) }))
}

// ---------- replay ----------
let toastT = 0
function toast(s) { const el = $('#toast'); el.textContent = s; el.classList.add('on'); clearTimeout(toastT); toastT = setTimeout(() => el.classList.remove('on'), 1400) }
async function setT(n, follow = true) {
  const prev = t
  t = Math.max(0, Math.min(END, n))
  const fresh = P.events.filter((e) => e.ci > prev && e.ci <= t)
  if (fresh.length && t - prev <= 3) toast(`已確認：${fresh.map((e) => e.name).join('、')}（${fresh.at(-1).confirmed_on}）`)
  if (sel && sel.e && sel.e.ci > t) sel = null
  if (!sel || sel.i > t) { const last = known().at(-1); sel = last ? { i: last.i, e: last } : { i: t, e: null } }
  render(); card(); marksList()
  if (follow) main.timeScale().setVisibleLogicalRange({ from: Math.max(0, t - 110), to: t + 8 })
}
function play(on) {
  clearInterval(timer); timer = null
  $('#r-play').setAttribute('aria-pressed', on); $('#r-play').textContent = on ? '暫停' : '播放'
  if (!on) return
  timer = setInterval(() => { if (t >= END) return play(false); setT(t + 1) }, 1000 / speed)
}
$('#r-play').onclick = () => play(!timer)
$('#r-back').onclick = () => { play(false); setT(t - 1) }
$('#r-fwd').onclick = () => { play(false); setT(t + 1) }
$('#r-t').oninput = (ev) => { play(false); setT(+ev.target.value) }
$('#r-speed').querySelectorAll('button').forEach((b) => (b.onclick = () => { speed = +b.dataset.s; $('#r-speed').querySelectorAll('button').forEach((x) => x.setAttribute('aria-pressed', x === b)); if (timer) play(true) }))
// ---------- entry ----------
function show(id) { ['#v-home', '#v-chart'].forEach((s) => ($(s).hidden = s !== id)) }
async function loadView() {
  play(false)
  const p = await getJSON(`/api/stock?${qs()}`)
  if (p.error) { $('#status').textContent = p.error; return }
  P = p; M = { marks: P.marks, pending: P.pending }
  END = P.dates.length - 1; t = END; sel = null
  boot(); trackLines(); notesList(); scoreRow(); stratBox(); backtestTab(); compareTab(); $('#hits').open = false; $('#hits-list').innerHTML = ''
  const last = known().at(-1); sel = last ? { i: last.i, e: last } : null
  setT(END)
  requestAnimationFrame(syncPanes)
}
// ---------- compare (0.7.0): every string from the server; a row click shows that stock ----------
function compareTab() {
  const C = P.compare
  $('#cmp').hidden = !!C; $('#cmp-body').hidden = !C
  if (!C) return
  $('#cmp-title').textContent = C.title
  $('#cmp-sum').innerHTML = C.summary.map((x) => `<li>${esc(x)}</li>`).join('')
  const head = `<tr>${C.head.map((h) => `<th>${esc(h)}</th>`).join('')}</tr>`
  const body = (rows) => rows.map((r) => `<tr data-sym="${esc(r.symbol)}" class="${r.refused ? 'refused' : 'go'}"${r.refused ? '' : ' tabindex="0"'}>${r.cells.map((c, j) => `<td${r.refused && j ? ` colspan="${C.head.length - 1}"` : ''}>${esc(c)}</td>`).join('')}</tr>`).join('')
  $('#cmp-head').innerHTML = head; $('#cmp-rows').innerHTML = body(C.rows)
  $('#cmp-against').hidden = !C.against
  if (C.against) { $('#cmp-against-title').textContent = C.against.title; $('#cmp-head2').innerHTML = head; $('#cmp-rows2').innerHTML = body(C.against.rows) }
  $('#cmp-trials').textContent = C.trials; $('#cmp-note').textContent = C.note
  document.querySelectorAll('#cmp-rows tr.go').forEach((tr) => {
    const go = async () => { const r = await post('/api/compare/open', { symbol: tr.dataset.sym }); if (r.error) toast(r.error) }
    tr.onclick = go; tr.onkeydown = (e) => { if (e.key === 'Enter') go() }
  })
}
function syncPanes() { const r = main.timeScale().getVisibleLogicalRange(); if (r) [cv, ci, cs, cf, cm].forEach((c) => c.timeScale().setVisibleLogicalRange(r)); redrawProfile() }
// ---------- tabs (0.5.0): the last tool picks the tab; a click holds until a tool changes it ----------
const TABS = ['chart', 'strategy', 'backtest', 'compare', 'log']
const fromHash = () => (TABS.includes(location.hash.slice(1)) ? location.hash.slice(1) : null)
function selectTab(k) {
  document.querySelectorAll('#rail [role=tab]').forEach((b) => {
    const on = b.dataset.tab === k
    b.setAttribute('aria-selected', on); b.tabIndex = on ? 0 : -1
    if (on) b.classList.remove('fresh')
  })
  document.querySelectorAll('[data-panel]').forEach((p) => (p.hidden = p.dataset.panel !== k))
  if (location.hash !== '#' + k) history.replaceState(null, '', '#' + k)
  if (k === 'chart' && booted) requestAnimationFrame(syncPanes)
  if (k === 'backtest' && ceq) requestAnimationFrame(() => { ceq.timeScale().fitContent(); cdd.timeScale().fitContent() })
}
const selected = () => $('#rail [aria-selected=true]').dataset.tab
function followTab(prev, v, first) {
  if (first) return selectTab(fromHash() || v.tab || 'chart')  // a reload keeps the tab in the address
  if (!v.tab || v.tab_rev === prev.tab_rev) return
  selectTab(v.tab)  // every tool action brings its tab forward
  ;(v.fresh || []).forEach((k) => k !== v.tab && $(`#rail [data-tab=${k}]`).classList.add('fresh'))  // also updated, out of sight
}
$('#rail').addEventListener('click', (ev) => { const b = ev.target.closest('[role=tab]'); if (b) selectTab(b.dataset.tab) })
$('#rail').addEventListener('keydown', (ev) => {
  const d = { ArrowDown: 1, ArrowUp: -1 }[ev.key]
  if (!d) return
  ev.preventDefault()
  const k = TABS[(TABS.indexOf(selected()) + d + TABS.length) % TABS.length]
  selectTab(k); $(`#rail [data-tab=${k}]`).focus()
})
addEventListener('hashchange', () => fromHash() && selectTab(fromHash()))
async function poll() {  // ponytail: one GET a second; SSE if many pages ever watch at once
  try {
    const v = await getJSON('/api/view')
    // A tab left open across an upgrade keeps the old script in memory: reload it.
    if (loadedVersion && v.version !== loadedVersion) return location.reload()
    if (v.rev && v.rev !== V.rev) { const prev = V; V = v; followTab(prev, v, !prev.rev); await loadView() }
  } catch (e) { console.error(e) /* e.g. the server restarted: try again next tick */ }
  setTimeout(poll, 1000)
}
let loadedVersion = null
let booted = false
function boot() {
  show('#v-chart')
  if (!booted) { setupCharts(); booted = true }
  rangeLines()
}
async function home() {
  const info = await getJSON('/api/info')
  $('#ver').textContent = 'v' + info.version
  loadedVersion = info.version  // the version this script came with
  $('#status').textContent = '尚未選擇股票'
  $('#stocks').innerHTML = info.stocks.map((s) => `<span class="tag">${esc(s)}</span>`).join('') || '<span class="tip">尚無紀錄。</span>'
  show('#v-home')
}

// ---------- glossary tooltips ----------
const tip = $('#tipbox')
function showTip(el) { tip.textContent = GLOSS[el.dataset.t]; tip.hidden = false; const r = el.getBoundingClientRect(), w = tip.offsetWidth, h = tip.offsetHeight
  tip.style.left = Math.max(16, Math.min(innerWidth - w - 16, r.left)) + 'px'; tip.style.top = (r.bottom + 8 + h > innerHeight ? r.top - h - 8 : r.bottom + 8) + 'px' }
document.addEventListener('mouseover', (ev) => { const x = ev.target.closest('.term'); if (x) showTip(x); else if (!document.activeElement?.classList.contains('term')) tip.hidden = true })
document.addEventListener('focusin', (ev) => { const x = ev.target.closest('.term'); if (x) showTip(x) })
document.addEventListener('click', (ev) => { const x = ev.target.closest('.term'); if (x) { x.focus(); showTip(x) } else tip.hidden = true })
addEventListener('scroll', () => { tip.hidden = true }, { passive: true })

// The in-sample hits: collapsed, loaded only when opened.
$('#hits').addEventListener('toggle', async () => {
  if (!$('#hits').open || $('#hits-list').innerHTML) return
  const r = await getJSON('/api/strategy/hits')
  $('#hits-list').innerHTML = r.rows.map((x) => `<li>${esc(x)}</li>`).join('') || '<li>無。</li>'
})
const repaint = () => { if (P && booted) { render(); card() } }
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', repaint)
window.__vibe = { setT, pick, zoom, get t() { return t }, get P() { return P } }
home(); poll()
