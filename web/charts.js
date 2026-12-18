// Calendar days come from the server. Keep gaps distinct from measured zeroes.
function activityBytes(bytes) {
  const units = ['Б', 'КБ', 'МБ', 'ГБ', 'ТБ']
  let unit = 0
  while (bytes >= 1000 && unit < units.length - 1) {
    bytes /= 1000
    unit++
  }
  return bytes.toLocaleString('ru-RU', {maximumFractionDigits:2})+' '+units[unit]
}

function bindDailyChart(host, client=null) {
  if (!host) return
  const metrics = client
    ? ['Трафик по IP, оценка', 'Время онлайн']
    : ['Трафик по ключам', 'Максимум одновременных IP']
  host.innerHTML = `<header class="activity-header">
    <h3>Активность</h3>
    <select aria-label="Показатель"><option value="traffic">${metrics[0]}</option><option value="online">${metrics[1]}</option></select>
    <div class="activity-range" role="group" aria-label="Период">
      ${[7,30,90].map(days=>`<button type="button" value="${days}" aria-pressed="${days===30}">${days} дней</button>`).join('')}
    </div>
    <button class="activity-refresh" type="button" title="Обновить" aria-label="Обновить график">${iconSvg('refresh')}</button>
  </header><div class="activity-body"></div>`
  const metric = host.querySelector('select')
  const refresh = host.querySelector('.activity-refresh')
  const body = host.querySelector('.activity-body')
  const ranges = host.querySelectorAll('.activity-range button')
  let revision = 0, days = 30

  async function drawSeries() {
    const id = ++revision, traffic = metric.value === 'traffic'
    refresh.disabled = true
    body.setAttribute('aria-busy','true')
    if (body.dataset.query !== metric.value+days || !body.children.length) {
      body.dataset.query = metric.value+days
      body.textContent = 'Загрузка данных…'
    }
    try {
      const result = await api('/api/stats/series?metric='+metric.value+'&days='+days)
      if (revision !== id) return
      const points = result.points
      if (client) {
        const params = new URLSearchParams({proxy:client.proxy,group:client.favorite?'favorite':'regular',exactIp:client.ip})
        const fresh = (await api('/api/stats/clients?'+params)).items[0]
        if (revision !== id) return
        if (!fresh) throw new Error('Нет данных для этого IP')
        const rows = traffic ? fresh.trafficSeries : fresh.onlineSeries
        const values = new Map((rows||[]).map(r=>[r.day, traffic ? r.bytes : r.seconds]))
        for (const point of points) {
          point.value = values.get(point.day) ?? null
          point.partial = point === points.at(-1) && point.value !== null
        }
      }
      const format = traffic ? activityBytes : client
        ? n => n < 60 ? n+' с' : fmtDurationJs(n)
        : n => n.toLocaleString('ru-RU')+' IP'
      renderDailySeries(body, points, format, !traffic && !client, metrics[metric.selectedIndex])
    } catch (e) {
      if (id===revision) body.textContent = 'Ошибка загрузки графика. '+e.message
    } finally {
      if (id===revision) {
        refresh.disabled = false
        body.setAttribute('aria-busy','false')
      }
    }
  }
  ranges.forEach(button => button.onclick = () => {
    days = Number(button.value)
    ranges.forEach(item => item.setAttribute('aria-pressed',String(item===button)))
    drawSeries()
  })
  metric.onchange = refresh.onclick = drawSeries
  drawSeries()
}

function renderDailySeries(body, points, format, peakOnly, label) {
  const measured = points.filter(p=>p.value!==null)
  if (!measured.length) {
    body.innerHTML = '<p class="activity-empty" role="status">За этот период пока нет измерений</p>'
    return
  }
  const short = new Intl.DateTimeFormat('ru-RU',{day:'numeric', month:'short',timeZone:'UTC'})
  const date = p => short.format(new Date(p.day+'T00:00:00Z')).replace(/\.$/,'')
  const value = p => p.value===null ? 'Нет данных' : format(p.value)
  const peak = measured.reduce((a,b)=>a.value>b.value?a:b)
  const total = measured.reduce((sum,p)=>sum+p.value,0)
  const level = p => peak.value && p.value ? 100*p.value/peak.value : 0
  const state = p => p.value===null?'missing':p.partial?'partial':'full'
  const detail = p => date(p)+' · '+value(p)+(p.partial?' · Неполные сутки':'')
  const fill = p => `<i class="activity-fill ${state(p)}" style="--level:${level(p)}%"></i>`
  const compact = measured.length <= 5
  const open = body.querySelector('details')?.open
  const rows = [...points].reverse().map(p=>`<tr class="${state(p)}">
    <th scope="row">${date(p)} ${esc(p.day.slice(0,4))}</th>
    <td>${p.value===null?'—':p.partial?'Неполные сутки':'Есть данные'}</td>
    <td>${esc(value(p))}</td></tr>`).join('')
  let plot
  if (compact) {
    plot = `<div class="activity-list">${measured.map(p=>`<div>
      <span>${date(p)}</span><div class="activity-track">${fill(p)}</div>
      <b>${esc(value(p))}</b></div>`).join('')}</div>`
  } else {
    const visible = points.slice(points.indexOf(measured[0]))
    const ticks = peak.value ? [peak.value, 0] : [0]
    if (peak.value && peak.value % 2 === 0) ticks.splice(1,0,peak.value/2)
    plot = `<div class="activity-plot">
      <div class="activity-scale">${ticks.map(n=>`<span>${esc(format(n))}</span>`).join('')}</div>
      <div class="activity-columns" role="group" aria-label="Значения по дням">
        ${visible.map((p,i)=>`<button type="button" tabindex="${i===visible.length-1?0:-1}" aria-label="${esc(detail(p))}">${fill(p)}</button>`).join('')}
      </div>
      <div class="activity-dates"><span>${date(visible[0])}</span><span>${date(visible[Math.floor(visible.length/2)])}</span><span>${date(visible.at(-1))}</span></div>
    </div>`
  }
  body.innerHTML = `<div class="activity-layout">
    <div class="activity-summary" role="status">
      <span>${peakOnly?'Пик за период':'Сумма за период'}</span>
      <strong>${esc(format(peakOnly?peak.value:total))}</strong>
      <span>${peakOnly?'Дата пика':'Пик за сутки'} <b>${peakOnly?date(peak):esc(value(peak))}</b></span>
      <span>Дней с данными <b>${measured.length} из ${points.length}</b></span>
    </div>
    <div class="activity-graph">
      <div class="activity-caption"><span>${date(points[0])} — ${date(points.at(-1))}</span>
      ${measured.some(p=>p.partial)?'<span class="activity-key">Неполные сутки</span>':''}</div>
      ${plot}
      ${compact?'':'<output></output>'}
    </div>
  </div>
  <details ${open?'open':''}><summary>Таблица значений</summary>
    <div tabindex="0"><table><thead><tr><th>Дата</th><th>Статус</th><th>${esc(label)}</th></tr></thead>
    <tbody>${rows}</tbody></table></div>
  </details>`
  if (compact) return
  const bars = [...body.querySelectorAll('.activity-columns button')]
  const output = body.querySelector('output')
  function show(index) {
    for (const bar of bars) bar.tabIndex = -1
    bars[index].tabIndex = 0
    output.textContent = bars[index].getAttribute('aria-label')
  }
  bars.forEach((bar,i)=>{
    bar.onpointerenter = bar.onfocus = bar.onclick = ()=>show(i)
    bar.onkeydown = e=>{
      const next = {ArrowLeft:i-1, ArrowRight:i+1, Home:0, End:bars.length-1}[e.key]
      if (next===undefined) return
      e.preventDefault()
      bars[Math.max(0,Math.min(next,bars.length-1))].focus()
    }
  })
  show(bars.length-1)
}

