// The server supplies the local dates, including days without a measurement.
function bindDailyChart(host, client=null) {
  if (!host) return
  const metrics = client
    ? ['Трафик по IP, оценка', 'Время онлайн, с']
    : ['Трафик по ключам', 'Максимум одновременных IP']
  host.innerHTML = `<div class="report-tools">
    <strong>Активность</strong>
    <select aria-label="Показатель"><option value="traffic">${metrics[0]}</option><option value="online">${metrics[1]}</option></select>
    <select aria-label="Период"><option>7</option><option selected>30</option><option>90</option></select> дней
    <button class="btn" type="button">Обновить</button>
    </div><div class="report-body" aria-live="polite"></div>`
  const [metric, period] = host.querySelectorAll('select')
  const body = host.querySelector('.report-body')
  let revision = 0
  async function drawSeries() {
    const id = ++revision, traffic = metric.value === 'traffic'
    try {
      const result = await api('/api/stats/series?metric='+metric.value+'&days='+period.value)
      if (revision !== id) return
      const points = result.points
      if (client) {
        const params = new URLSearchParams({proxy:client.proxy,group:client.favorite?'favorite':'regular',exactIp:client.ip})
        const fresh = (await api('/api/stats/clients?'+params)).items[0]
        if (!fresh) throw new Error('Нет данных для этого IP')
        client = fresh
        if (revision !== id) return
        const rows = traffic ? client.trafficSeries : client.onlineSeries
        const values = new Map((rows||[]).map(r=>[r.day, traffic ? r.bytes : r.seconds]))
        for (const point of points) {
          point.value = values.get(point.day) ?? null
          point.partial = point === points.at(-1) && point.value !== null
        }
      }
      const measured = points.filter(p=>p.value!==null)
      const value = p => {
        if (p.value === null) return 'Нет данных'
        const text = traffic ? fmtBytesJs(p.value) : client ? fmtDurationJs(p.value) : p.value.toLocaleString() + ' IP'
        return text + (p.partial ? ' *' : '')
      }
      const maximum = Math.max(1,...measured.map(p=>p.value))
      const total = measured.reduce((sum,p)=>sum+p.value,0)
      const summary = traffic ? 'Сумма за период · '+fmtBytesJs(total) : client ? 'Сумма за период · '+fmtDurationJs(total) : 'Максимум · '+Math.max(...measured.map(p=>p.value))+' IP'
      const since = client ? measured[0]?.day : result.since
      const bars = points.map(p=>`<span title="${esc(p.day+' · '+value(p))}" style="--level:${p.value===null?0:Math.max(1,100*p.value/maximum)}%"></span>`).join('')
      const rows = points.map(p=>`<tr><th scope="row">${esc(p.day)}</th><td>${esc(value(p))}</td></tr>`).join('')
      body.innerHTML = `<div class="report-tools"><strong>${measured.length?esc(summary):'Пока нет измерений'}</strong>
        <span>${since?'Данные с '+esc(since):'Сбор начнётся с первого измерения'} · ${measured.length} из ${points.length} дней с данными · * неполные сутки</span></div>
        <div class="report-bars" aria-hidden="true">${bars}</div>
        <div class="report-axis"><span>${esc(points[0].day)}</span><output>Пропуск означает отсутствие данных</output><span>${esc(points.at(-1).day)}</span></div>
        <details><summary>Таблица значений</summary><div tabindex="0"><table><thead><tr><th>Дата</th><th>${metrics[metric.selectedIndex]}</th></tr></thead><tbody>${rows}</tbody></table></div></details>`
      body.querySelectorAll('.report-bars span').forEach(bar=>{
        bar.onpointerenter = ()=>{body.querySelector('output').textContent=bar.title}
      })
    } catch (e) {
      if (id===revision) body.textContent = 'Ошибка загрузки графика. '+e.message
    }
  }
  metric.onchange = period.onchange = host.querySelector('button').onclick = drawSeries
  drawSeries()
}
