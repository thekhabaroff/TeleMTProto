function ipSortValue(ip){const parts=String(ip||'').split('.');if(parts.length===4&&parts.every(x=>/^\d+$/.test(x))){return parts.reduce((n,x)=>n*256+Number(x),0)}return String(ip||'')}
function compareClientIp(a,b){const av=ipSortValue(a.ip),bv=ipSortValue(b.ip);if(typeof av==='number'&&typeof bv==='number')return av-bv;return String(a.ip||'').localeCompare(String(b.ip||''),undefined,{numeric:true})}
function compareClientGeo(a,b,field){const av=String((geoParts(a)[field]||'—')).trim();const bv=String((geoParts(b)[field]||'—')).trim();return av.localeCompare(bv,'ru-RU',{numeric:true,sensitivity:'base'})}
function clientStatus(c){return c.blocked?'blocked':(c.online?'online':'offline')}
function clientStatusFilterLabel(cls){const g=clientGroupControl(cls);return {all:'Все статусы',online:'Только онлайн',offline:'Только оффлайн',blocked:'Только заблокированные'}[g.statusFilter]||'Все статусы'}
function clientSortModeLabel(cls){const g=clientGroupControl(cls);return {proxy:'Прокси',ip:'IP-адрес',country:'Страна',region:'Регион',city:'Город',provider:'ПРОВАЙДЕР',activeSince:'Статус',dayTraffic:'Трафик за сутки',totalTraffic:'Сумма трафика',totalSeconds:'Сумма времени'}[g.sortMode]||'Статус'}
function clientSortIconClass(value){return {proxy:'geo',ip:'ip',country:'geo',region:'geo',city:'geo',provider:'geo',activeSince:'connect',dayTraffic:'traffic',totalTraffic:'traffic',totalSeconds:'time'}[value]||'connect'}
function clientStatusOption(value,label,cls){const g=clientGroupControl(cls);return `<button class="client-menu-item ${g.statusFilter===value?'active':''}" data-client-status-set="${value}" data-client-group-cls="${esc(cls)}" type="button"><span class="client-menu-dot ${value}"></span><span>${label}</span></button>`}
function clientSortOption(value,label,cls){const g=clientGroupControl(cls);return `<button class="client-menu-item ${g.sortMode===value?'active':''}" data-client-sort-set="${value}" data-client-group-cls="${esc(cls)}" type="button"><span class="sort-option-icon ${clientSortIconClass(value)}"></span><span>${label}</span></button>`}
function clientSortLabel(cls){const g=clientGroupControl(cls);if(g.sortMode==='proxy')return g.sortDir==='asc'?'Прокси по алфавиту':'Прокси в обратном порядке';if(g.sortMode==='ip')return g.sortDir==='asc'?'IP по возрастанию':'IP по убыванию';if(g.sortMode==='country')return g.sortDir==='asc'?'Страна по алфавиту':'Страна в обратном порядке';if(g.sortMode==='region')return g.sortDir==='asc'?'Регион по алфавиту':'Регион в обратном порядке';if(g.sortMode==='city')return g.sortDir==='asc'?'Город по алфавиту':'Город в обратном порядке';if(g.sortMode==='provider')return g.sortDir==='asc'?'Провайдер по алфавиту':'Провайдер в обратном порядке';if(g.sortMode==='dayTraffic')return g.sortDir==='desc'?'Больше суточного трафика сверху':'Меньше суточного трафика сверху';if(g.sortMode==='totalTraffic')return g.sortDir==='desc'?'Больше трафика сверху':'Меньше трафика сверху';if(g.sortMode==='totalSeconds')return g.sortDir==='desc'?'Больше времени сверху':'Меньше времени сверху';return g.sortDir==='desc'?'Недавние сверху':'Давние сверху'}
function clientSortIcon(){const asc=state.clientSortDir==='asc';return `<svg class="sort-dir-svg" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 ${asc?'19':'5'}V${asc?'5':'19'}"/><path d="${asc?'M7 10l5-5 5 5':'M7 14l5 5 5-5'}"/></svg>`}
function clientSortArrow(mode,cls){const g=clientGroupControl(cls);const active=g.sortMode===mode;const asc=g.sortDir==='asc';return `<svg class="client-sort-arrow ${active?'active':''}" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 ${asc?'19':'5'}V${asc?'5':'19'}"/><path d="${asc?'M7 10l5-5 5 5':'M7 14l5 5 5-5'}"/></svg>`}
function clientSearchIcon(extra=''){return `<span class="client-search-icon ${extra}" aria-hidden="true"></span>`}
function clientFilterIcon(extra='',attrs=''){return `<svg class="client-filter-icon ${extra}" ${attrs} viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16l-6.4 7.3v5.2l-3.2 1.7v-6.9L4 5z"/></svg>`}
function clientResizeHandle(index,columnScope='clients'){return `<span class="client-col-resize" data-client-col-resize="${index}" data-client-col-scope="${esc(columnScope)}" role="separator" aria-orientation="vertical" title="Изменить ширину колонки"></span>`}
function clientHeadCell(index,content,cls='',key='',columnScope='clients'){return `<div class="client-head-cell ${cls}" data-client-col="${index}" data-client-col-key="${esc(key)}" data-client-col-drag="${esc(key)}" data-client-col-scope="${esc(columnScope)}" draggable="true">${content}${clientResizeHandle(index,columnScope)}</div>`}
function clientSortHead(mode,label,iconClass,index,search=false,key=mode,cls='regular',columnScope='clients'){
const g=clientGroupControl(cls),active=g.sortMode===mode;
const hint=mode==='dayTraffic'?'С начала календарных суток по часовому поясу сервера; не последние 24 часа.':mode==='totalTraffic'?'С момента начала сбора статистики панелью.':mode==='totalSeconds'?'Сумма времени, учтённого по сессиям Telemt.':'';
const sortText=active?clientSortLabel(cls):'Сортировать: '+label;
const title=hint?sortText+'. '+hint:sortText;
const icon=search?clientSearchIcon('clickable '+(String(g.filters[key]||'').trim()?'filtered':'')):'<span class="client-head-spacer"></span>';
const markup='<button class="client-head-sort '+(active?'active':'')+'" data-client-sort-mode="'+mode+'" data-client-group-cls="'+esc(cls)+'" type="button" title="'+esc(title)+'" aria-label="'+esc(title)+'">'+icon+'<span class="client-head-title">'+label+'</span>'+clientSortArrow(mode,cls)+'</button>';
return clientHeadCell(index,markup,key+'-head',key,columnScope);
}
function clientTextFilterHead(field,label,index,cls='regular',columnScope='clients'){return clientSortHead(field,label,'',index,false,field,cls,columnScope)}
function clientStatusFilterHead(index,cls='regular',columnScope='clients'){return clientSortHead('activeSince','СТАТУС','',index,false,'activeSince',cls,columnScope)}
function clientColumnHead(key,index,cls='regular',columnScope='clients'){const map={ip:()=>clientTextFilterHead('ip','IP-АДРЕС',index,cls,columnScope),country:()=>clientTextFilterHead('country','СТРАНА',index,cls,columnScope),region:()=>clientTextFilterHead('region','РЕГИОН',index,cls,columnScope),city:()=>clientTextFilterHead('city','ГОРОД',index,cls,columnScope),provider:()=>clientTextFilterHead('provider','ПРОВАЙДЕР',index,cls,columnScope),activeSince:()=>clientStatusFilterHead(index,cls,columnScope),dayTraffic:()=>clientSortHead('dayTraffic','ТРАФИК ЗА СУТКИ','traffic',index,false,'dayTraffic',cls,columnScope),totalTraffic:()=>clientSortHead('totalTraffic','СУММА ТРАФИКА','traffic',index,false,'totalTraffic',cls,columnScope),totalSeconds:()=>clientSortHead('totalSeconds','СУММА ВРЕМЕНИ','time',index,false,'totalSeconds',cls,columnScope),actions:()=>clientHeadCell(index,'<span class="client-head-title">УПРАВЛЕНИЕ</span>','actions-head','actions',columnScope)};return (map[key]||map.ip)()}
function clientFilterToolbar(cls='regular'){
const g=clientGroupControl(cls),filters=g.draftFilters||g.filters||{},hasFilters=!!String(g.quickSearch||'').trim()||g.statusFilter!=='all'||Object.values(filters).some(value=>String(value||'').trim())||Object.values(g.filters||{}).some(value=>String(value||'').trim());
const statuses=[['all','Все статусы'],['online','Онлайн'],['offline','Оффлайн'],['blocked','Заблокированные']].map(([value,label])=>`<option value="${value}" ${g.statusFilter===value?'selected':''}>${label}</option>`).join('');
const fields=[['proxy','Прокси'],['ip','IP-адрес'],['country','Страна'],['region','Регион'],['city','Город'],['provider','ПРОВАЙДЕР']].map(([field,label])=>`<label class="client-advanced-field"><span>${label}</span><input data-client-advanced-filter data-client-filter-field="${field}" data-client-group-cls="${esc(cls)}" value="${esc(filters[field]||'')}" placeholder="${label}"></label>`).join('');
const advancedActions=`<div class="client-advanced-actions"><button class="btn primary" data-client-advanced-apply data-client-group-cls="${esc(cls)}" type="button">Применить</button></div>`;
return `${historyTools(cls)}<div class="client-filter-toolbar"><label class="client-quick-search"><span class="client-search-icon" aria-hidden="true"></span><input data-client-quick-search data-client-group-cls="${esc(cls)}" value="${esc(g.quickSearch||'')}" placeholder="Поиск по IP, городу или провайдеру" aria-label="Поиск по IP, городу или провайдеру"></label><label class="client-status-select"><span>Статус</span><select data-client-status-select data-client-group-cls="${esc(cls)}">${statuses}</select></label><button class="client-filter-reset" data-client-filter-clear data-client-group-cls="${esc(cls)}" type="button" ${hasFilters?'':'disabled'}>Сбросить</button><details class="client-advanced-filters" data-client-advanced-toggle data-client-group-cls="${esc(cls)}" ${g.filtersOpen?'open':''}><summary>Фильтры по полям</summary><div class="client-advanced-grid">${fields}${advancedActions}</div></details></div>`
}
function clientSortControls(cls='regular'){return `${clientFilterToolbar(cls)}<div class="client-sortbar">${(state.clientColumnOrder||clientColumnKeys).map((key,index)=>clientColumnHead(key,index,cls)).join('')}</div>`}
function filteredClients(list,cls='regular'){const g=clientGroupControl(cls);let out=list||[];if(g.statusFilter!=='all')out=out.filter(c=>clientStatus(c)===g.statusFilter);const quick=String(g.quickSearch||'').trim().toLocaleLowerCase();if(quick)out=out.filter(c=>{const geo=geoParts(c);return [c.ip,c.proxyName,c.proxy,c.provider,geo.country,geo.region,geo.city].some(value=>String(value||'').toLocaleLowerCase().includes(quick))});const filters=g.filters||{};['proxy','ip','country','region','city','provider'].forEach(field=>{const q=String(filters[field]||'').trim().toLocaleLowerCase();if(!q)return;out=out.filter(c=>String(field==='proxy'?(c.proxyName||c.proxy||''):field==='ip'?c.ip:field==='provider'?(c.provider||''):(geoParts(c)[field]||'')).toLocaleLowerCase().includes(q))});return out}
function sortedClients(list,cls='regular'){const g=clientGroupControl(cls);const dir=g.sortDir==='asc'?1:-1;return [...(list||[])].sort((a,b)=>{let v=0;if(g.sortMode==='proxy')v=String(a.proxyName||a.proxy||'').localeCompare(String(b.proxyName||b.proxy||''),'ru-RU',{numeric:true,sensitivity:'base'});else if(g.sortMode==='ip')v=compareClientIp(a,b);else if(['country','region','city'].includes(g.sortMode))v=compareClientGeo(a,b,g.sortMode);else if(g.sortMode==='provider')v=String(a.provider||'—').localeCompare(String(b.provider||'—'),'ru-RU',{numeric:true,sensitivity:'base'});else if(g.sortMode==='dayTraffic')v=Number(a.dayTraffic||0)-Number(b.dayTraffic||0);else if(g.sortMode==='totalTraffic')v=Number(a.totalTraffic||0)-Number(b.totalTraffic||0);else if(g.sortMode==='totalSeconds')v=Number(a.totalSeconds||0)-Number(b.totalSeconds||0);else{const av=Number(a.lastSeen||a.activeSince||a.firstSeen||0),bv=Number(b.lastSeen||b.activeSince||b.firstSeen||0);v=av-bv}if(v===0)v=compareClientIp(a,b);return v*dir})}
function geoParts(c){const raw=String(c.geo||'').trim();if(!raw||raw==='—'||raw==='Геолокация неизвестна')return {country:'—',region:'—',city:'—'};const parts=raw.split(',').map(x=>x.trim()).filter(Boolean);return {country:parts[0]||'—',region:parts.length>2?parts[1]:'—',city:parts.length>2?parts.slice(2).join(', '):(parts[1]||'—')}}
function pluralRu(n,one,few,many){n=Math.abs(Number(n)||0);const n10=n%10,n100=n%100;if(n10===1&&n100!==11)return one;if(n10>=2&&n10<=4&&(n100<12||n100>14))return few;return many}
function relativeSeen(ts,online=false){if(online)return panelText('В сети');ts=Number(ts||0);if(!ts)return '—';const diff=Math.max(0,Math.floor(Date.now()/1000-ts)),units=[['year',31536000,'год','года','лет'],['month',2592000,'месяц','месяца','месяцев'],['day',86400,'день','дня','дней'],['hour',3600,'час','часа','часов'],['minute',60,'минута','минуты','минут']];for(const unit of units){if(diff<unit[1])continue;const count=Math.floor(diff/unit[1]);if(currentPanelLanguage==='ru')return `${count} ${pluralRu(count,unit[2],unit[3],unit[4])} назад`;const locales={en:'en-US',de:'de-DE',tr:'tr-TR',pl:'pl-PL'};return new Intl.RelativeTimeFormat(locales[currentPanelLanguage]||'en-US',{numeric:'always'}).format(-count,unit[0])}return panelText('только что')}
function mapEmbedUrl(lat,lon){const d=.08;const bbox=[lon-d,lat-d,lon+d,lat+d].map(v=>v.toFixed(5)).join('%2C');return `https://www.openstreetmap.org/export/embed.html?bbox=${bbox}&layer=mapnik&marker=${lat.toFixed(5)}%2C${lon.toFixed(5)}`}
function mapOpenUrl(lat,lon){return `https://www.openstreetmap.org/?mlat=${lat.toFixed(5)}&mlon=${lon.toFixed(5)}#map=10/${lat.toFixed(5)}/${lon.toFixed(5)}`}
function ensureMapModal(){let modal=document.getElementById('geoMapModal');if(modal)return modal;document.body.insertAdjacentHTML('beforeend','<div class="map-modal" id="geoMapModal" aria-hidden="true"><section class="map-card" role="dialog" aria-modal="true" aria-label="Карта IP"><div class="map-head"><div><div class="map-title" id="geoMapTitle"></div><div class="map-subtitle" id="geoMapSubtitle"></div></div><button class="map-close" data-map-close type="button" aria-label="Закрыть">×</button></div><iframe class="map-frame" id="geoMapFrame" loading="lazy" referrerpolicy="no-referrer"></iframe><a class="map-open" id="geoMapOpen" target="_blank" rel="noopener">Открыть в OpenStreetMap</a></section></div>');modal=document.getElementById('geoMapModal');modal.onclick=e=>{if(e.target===modal)closeGeoMap()};modal.querySelector('[data-map-close]').onclick=closeGeoMap;return modal}
function closeGeoMap(){const modal=document.getElementById('geoMapModal');if(!modal)return;modal.classList.remove('show');modal.setAttribute('aria-hidden','true');setTimeout(()=>{const frame=document.getElementById('geoMapFrame');if(frame&&!modal.classList.contains('show'))frame.src='about:blank'},180)}
function showGeoMap(ip,geo,lat,lon){lat=Number(lat);lon=Number(lon);if(!Number.isFinite(lat)||!Number.isFinite(lon)){notify('Координаты для этого IP пока не получены','bad');return}const modal=ensureMapModal();document.getElementById('geoMapTitle').textContent=ip;document.getElementById('geoMapSubtitle').textContent=geo||'Геолокация неизвестна';document.getElementById('geoMapFrame').src=mapEmbedUrl(lat,lon);document.getElementById('geoMapOpen').href=mapOpenUrl(lat,lon);modal.classList.add('show');modal.setAttribute('aria-hidden','false')}
function ensureClientChartModal(){let modal=document.getElementById('clientChartModal');if(modal)return modal;document.body.insertAdjacentHTML('beforeend','<div class="client-chart-modal" id="clientChartModal" aria-hidden="true"><section class="client-chart-card" role="dialog" aria-modal="true" aria-label="График пользователя"><div class="client-chart-modal-head"><div><div class="client-chart-modal-title" id="clientChartModalTitle"></div><div class="client-chart-modal-subtitle" id="clientChartModalSubtitle"></div></div><button class="map-close" data-client-chart-close type="button" aria-label="Закрыть">×</button></div><div class="client-chart-modal-body" id="clientChartModalBody"></div></section></div><div class="activity-tooltip" id="activityTooltip" role="status" aria-live="polite"><strong class="activity-tooltip-date"></strong><span class="activity-tooltip-row"><i class="traffic"></i>Трафик <b data-activity-traffic></b></span><span class="activity-tooltip-row"><i class="online"></i>Онлайн <b data-activity-online></b></span></div>');modal=document.getElementById('clientChartModal');modal.onclick=e=>{if(e.target===modal)closeClientChartModal()};modal.querySelector('[data-client-chart-close]').onclick=closeClientChartModal;return modal}
function hideActivityTooltip(){document.getElementById('activityTooltip')?.classList.remove('show')}
function positionActivityTooltip(target,x,y){const tip=document.getElementById('activityTooltip');if(!tip||!target)return;tip.querySelector('.activity-tooltip-date').textContent=target.dataset.chartDate||'—';tip.querySelector('[data-activity-traffic]').textContent=target.dataset.chartTraffic||'0B';tip.querySelector('[data-activity-online]').textContent=target.dataset.chartOnline||'0м';tip.classList.add('show');const width=tip.offsetWidth||190,height=tip.offsetHeight||82;let left=x+13,top=y-height/2;if(left+width+9>window.innerWidth)left=x-width-13;left=Math.max(8,left);top=Math.max(8,Math.min(window.innerHeight-height-8,top));tip.style.left=`${Math.round(left)}px`;tip.style.top=`${Math.round(top)}px`}
function bindActivityChart(){document.querySelectorAll('.activity-chart-day').forEach(day=>{day.onpointerenter=e=>positionActivityTooltip(day,e.clientX,e.clientY);day.onpointermove=e=>positionActivityTooltip(day,e.clientX,e.clientY);day.onpointerleave=hideActivityTooltip;day.onfocus=()=>{const r=day.getBoundingClientRect();positionActivityTooltip(day,r.left+r.width/2,r.top+r.height/2)};day.onblur=hideActivityTooltip})}
function closeClientChartModal(){const modal=document.getElementById('clientChartModal');if(!modal)return;hideActivityTooltip();modal.classList.remove('show');modal.setAttribute('aria-hidden','true')}
async function showClientChart(proxyName,ip){
const clients=Object.values(state.clientPages[proxyName]||{}).flatMap(page=>page.items)
let c=clients.find(c=>c.ip===ip)
if(!c){
 const seen=state.access?.history?.find(c=>c.proxy===proxyName&&c.ip===ip)
 const params=new URLSearchParams({proxy:proxyName,group:seen?.favorite?'favorite':'regular',exactIp:ip})
 try{c=(await api('/api/stats/clients?'+params)).items[0]}catch(e){return notify(e.message,'bad')}
}
if(!c)return notify('Нет данных для этого IP','bad')
const geo=geoParts(c);const modal=ensureClientChartModal();document.getElementById('clientChartModalTitle').textContent=c.ip;document.getElementById('clientChartModalSubtitle').textContent=[geo.country,geo.region,geo.city].filter(x=>x&&x!=='—').join(', ')||'Геолокация неизвестна';document.getElementById('clientChartModalBody').innerHTML=`<div class="client-chart-modal-stats"><div><span>Статус</span><strong>${esc(relativeSeen(c.lastSeen,c.online))}</strong></div><div><span>Трафик за сутки</span><strong>${esc(c.dayTrafficHuman||'0B')}</strong></div><div><span>Сумма трафика</span><strong>${esc(c.totalTrafficHuman||'0B')}</strong></div><div><span>Сумма времени</span><strong>${esc(fmtDurationJs(c.totalSeconds))}</strong></div></div><section class="daily-chart"></section>`;bindDailyChart(modal.querySelector(".daily-chart"),c);modal.classList.add('show');modal.setAttribute('aria-hidden','false')}
function positionClientDropdown(wrap){if(!wrap)return;const trigger=wrap.querySelector('[data-client-text-filter-toggle],[data-client-menu-toggle]');if(!trigger)return;const isTextFilter=wrap.classList.contains('text-filter');const isHeadFilter=isTextFilter||wrap.classList.contains('status-menu');const rect=(isHeadFilter?(wrap.closest('.client-head-cell')||trigger):trigger).getBoundingClientRect();const width=isTextFilter?Math.max(80,rect.width):Math.max(190,rect.width);let left=Math.max(8,Math.min(window.innerWidth-width-8,rect.left));let top=isTextFilter?rect.top+Math.max(0,(rect.height-30)/2):rect.bottom+6;if(!isTextFilter&&top+190>window.innerHeight)top=Math.max(8,rect.top-190);wrap.style.setProperty('--client-menu-left',`${left}px`);wrap.style.setProperty('--client-menu-top',`${Math.max(8,top)}px`);wrap.style.setProperty('--client-menu-width',`${width}px`)}
function positionClientAdvancedFilters(details){if(!details||!details.open)return;const summary=details.querySelector('summary'),grid=details.querySelector('.client-advanced-grid');if(!summary||!grid)return;const rect=summary.getBoundingClientRect(),width=Math.min(560,window.innerWidth-32);let left=Math.max(16,Math.min(window.innerWidth-width-16,rect.right-width)),top=rect.bottom+6;const height=grid.offsetHeight||160;if(top+height>window.innerHeight)top=Math.max(8,rect.top-height-6);grid.style.setProperty('--client-filter-left',`${left}px`);grid.style.setProperty('--client-filter-top',`${top}px`)}
function positionOpenClientDropdowns(){document.querySelectorAll('.client-dropdown.open').forEach(positionClientDropdown);document.querySelectorAll('.client-advanced-filters[open]').forEach(positionClientAdvancedFilters)}
function alignStatsPanelBorder(){const panel=document.querySelector('.stats-proxy-panel');const tabs=document.querySelector('.stats-tabs');const active=tabs&&tabs.querySelector('.stats-tab.active');if(!panel||!tabs||!active)return;const panelRect=panel.getBoundingClientRect();const activeRect=active.getBoundingClientRect();const left=Math.max(0,Math.round(activeRect.left-panelRect.left));panel.style.setProperty('--active-tab-left',`${left}px`);panel.style.setProperty('--active-tab-width',`${Math.round(activeRect.width)}px`)}
function scheduleStatsPanelAlign(){requestAnimationFrame(()=>{alignStatsPanelBorder();setTimeout(alignStatsPanelBorder,60)})}
function alignAccessPanelBorder(){const panel=document.querySelector('.access-tab-panel');const tabs=document.querySelector('.access-tabs');const active=tabs&&tabs.querySelector('.access-tab.active');if(!panel||!tabs||!active)return;const panelRect=panel.getBoundingClientRect(),activeRect=active.getBoundingClientRect();const rawLeft=activeRect.left-panelRect.left;const left=Math.max(0,Math.round(rawLeft));const right=Math.min(Math.round(panelRect.width),Math.round(rawLeft+activeRect.width));panel.style.setProperty('--access-tab-left',`${left}px`);panel.style.setProperty('--access-tab-width',`${Math.max(0,right-left)}px`)}
function scheduleAccessPanelAlign(){requestAnimationFrame(()=>{alignAccessPanelBorder();setTimeout(alignAccessPanelBorder,60)})}
function applyClientGridStyle(){document.querySelectorAll('.client-groups').forEach(el=>el.setAttribute('style',el.classList.contains('access-client-groups')?accessClientGridStyle():clientGridStyle()))}
function setClientSeparatorHover(handle,on){const group=handle&&handle.closest('.client-group-inner');if(!group)return;if(!on){group.classList.remove('separator-hover');return}const h=handle.getBoundingClientRect();const g=group.getBoundingClientRect();group.style.setProperty('--client-hover-x',`${Math.round(h.left+h.width/2-g.left)}px`);group.classList.add('separator-hover')}
function startClientColumnResize(e){e.preventDefault();e.stopPropagation();const handle=e.currentTarget,index=Number(handle.dataset.clientColResize),access=handle.dataset.clientColScope==='access';if(!Number.isInteger(index))return;const startX=e.clientX,startWidths=access?normalizedAccessClientColumnWidths():normalizedClientColumnWidths(),minimum=position=>access?accessClientColumnMin(position):clientColumnMin(position),last=startWidths.length-1;document.body.classList.add('client-resizing');setClientSeparatorHover(handle,true);const move=ev=>{const widths=startWidths.slice(),delta=Math.round(ev.clientX-startX);if(index<last){const shrink=startWidths[index]-minimum(index),grow=startWidths[index+1]-minimum(index+1),bounded=Math.max(-shrink,Math.min(grow,delta));widths[index]=startWidths[index]+bounded;widths[index+1]=startWidths[index+1]-bounded}else widths[index]=Math.max(minimum(index),startWidths[index]+delta);if(access)state.accessClientColumnWidths=widths;else state.clientColumnWidths=widths;applyClientGridStyle();setClientSeparatorHover(handle,true);positionOpenClientDropdowns()};const up=()=>{document.body.classList.remove('client-resizing');setClientSeparatorHover(handle,false);if(access)rememberAccessClientColumnWidths();else rememberClientColumnWidths();window.removeEventListener('pointermove',move);window.removeEventListener('pointerup',up);window.removeEventListener('pointercancel',up)};window.addEventListener('pointermove',move);window.addEventListener('pointerup',up);window.addEventListener('pointercancel',up)}
function startClientColumnDrag(e){if(e.target.closest&&e.target.closest('.client-col-resize,input,.client-ip-clear')){e.preventDefault();return}const key=e.currentTarget.dataset.clientColDrag,scope=e.currentTarget.dataset.clientColScope||'clients';if(!key)return;state.dragColumnKey=key;state.dragColumnScope=scope;e.currentTarget.classList.add('dragging');try{e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('text/plain',key)}catch(err){}}
function overClientColumnDrag(e){const key=e.currentTarget.dataset.clientColDrag,scope=e.currentTarget.dataset.clientColScope||'clients';if(!key||key===state.dragColumnKey||scope!==(state.dragColumnScope||'clients'))return;e.preventDefault();e.currentTarget.classList.add('drag-over');try{e.dataTransfer.dropEffect='move'}catch(err){}}
function leaveClientColumnDrag(e){e.currentTarget.classList.remove('drag-over')}
function rerenderClientGridView(){return state.tab==='access'?renderAccessFromState():reloadUsersView(false)}
function dropClientColumn(e){e.preventDefault();const target=e.currentTarget.dataset.clientColDrag,scope=e.currentTarget.dataset.clientColScope||'clients',source=state.dragColumnKey||(e.dataTransfer&&e.dataTransfer.getData('text/plain'));if(!source||!target||source===target||scope!==(state.dragColumnScope||'clients'))return;const access=scope==='access',order=(access?(state.accessClientColumnOrder||accessClientColumnKeys):(state.clientColumnOrder||clientColumnKeys)).slice(),widths=access?normalizedAccessClientColumnWidths():normalizedClientColumnWidths(),from=order.indexOf(source),to=order.indexOf(target);if(from<0||to<0)return;const moved=order.splice(from,1)[0],movedWidth=widths.splice(from,1)[0];order.splice(to,0,moved);widths.splice(to,0,movedWidth);if(access){state.accessClientColumnOrder=order;state.accessClientColumnWidths=widths;rememberAccessClientColumnOrder();rememberAccessClientColumnWidths()}else{state.clientColumnOrder=order;state.clientColumnWidths=widths;rememberClientColumnOrder();rememberClientColumnWidths()}rerenderClientGridView()}
function endClientColumnDrag(){document.querySelectorAll('.client-head-cell.dragging,.client-head-cell.drag-over').forEach(x=>x.classList.remove('dragging','drag-over'));state.dragColumnKey='';state.dragColumnScope=''}
function bindClientGridControls(rerender=rerenderClientGridView){
bindHistoryTools(rerender);
document.querySelectorAll('[data-client-menu-toggle]').forEach(b=>b.onclick=e=>{e.stopPropagation();const wrap=b.closest('.client-dropdown');if(!wrap)return;const open=wrap.classList.contains('open');document.querySelectorAll('.client-dropdown.open').forEach(x=>{if(x!==wrap){x.classList.remove('open');x.querySelector('[data-client-menu-toggle]')?.setAttribute('aria-expanded','false')}});wrap.classList.toggle('open',!open);b.setAttribute('aria-expanded',!open?'true':'false');if(!open){positionClientDropdown(wrap);setTimeout(()=>positionClientDropdown(wrap),20)}});
document.querySelectorAll('[data-client-text-filter-toggle]').forEach(b=>b.onclick=e=>{e.stopPropagation();const wrap=b.closest('.client-dropdown');if(!wrap)return;const open=wrap.classList.contains('open');document.querySelectorAll('.client-dropdown.open').forEach(x=>{if(x!==wrap)x.classList.remove('open')});wrap.classList.toggle('open',!open);const input=wrap.querySelector('[data-client-text-filter-input]');if(!open){positionClientDropdown(wrap);setTimeout(()=>{positionClientDropdown(wrap);if(input){input.focus();input.select()}},40)}});
document.querySelectorAll('[data-client-text-filter-input]').forEach(input=>{input.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();const g=clientGroupControl(input.dataset.clientGroupCls||'regular');const field=input.dataset.clientFilterField||'ip';g.filters[field]=input.value.trim();rememberClientGroupControls();rerender()}else if(e.key==='Escape'){input.closest('.client-dropdown')?.classList.remove('open')}};input.onchange=()=>{const g=clientGroupControl(input.dataset.clientGroupCls||'regular');const field=input.dataset.clientFilterField||'ip';g.filters[field]=input.value.trim();rememberClientGroupControls();rerender()}});
document.querySelectorAll('[data-client-text-clear]').forEach(b=>b.onclick=e=>{e.stopPropagation();const g=clientGroupControl(b.dataset.clientGroupCls||'regular');const field=b.dataset.clientFilterField||'ip';g.filters[field]='';rememberClientGroupControls();rerender()});
document.querySelectorAll('[data-client-quick-search]').forEach(input=>{input.oninput=()=>{const cls=input.dataset.clientGroupCls||'regular',g=clientGroupControl(cls),cursor=input.selectionStart;g.quickSearch=input.value;rememberClientGroupControls();clearTimeout(input._quickSearchTimer);input._quickSearchTimer=setTimeout(()=>{rerender();const next=document.querySelector(`[data-client-quick-search][data-client-group-cls="${CSS.escape(cls)}"]`);if(next){next.focus();try{next.setSelectionRange(cursor,cursor)}catch(e){}}},160)}});
document.querySelectorAll('[data-client-status-select]').forEach(select=>select.onchange=()=>{clientGroupControl(select.dataset.clientGroupCls||'regular').statusFilter=select.value;rememberClientGroupControls();rerender()});
document.querySelectorAll('[data-client-advanced-filter]').forEach(input=>input.oninput=()=>{const cls=input.dataset.clientGroupCls||'regular',g=clientGroupControl(cls);g.draftFilters[input.dataset.clientFilterField||'ip']=input.value.trim();g.filtersOpen=true;rememberClientGroupControls();const reset=document.querySelector(`[data-client-filter-clear][data-client-group-cls="${CSS.escape(cls)}"]`);if(reset)reset.disabled=false});
document.querySelectorAll('[data-client-advanced-apply]').forEach(button=>button.onclick=()=>{const g=clientGroupControl(button.dataset.clientGroupCls||'regular');g.filters={...g.draftFilters};g.filtersOpen=true;rememberClientGroupControls();rerender()});
document.querySelectorAll('[data-client-advanced-toggle]').forEach(details=>details.ontoggle=()=>{const g=clientGroupControl(details.dataset.clientGroupCls||'regular');g.filtersOpen=details.open;rememberClientGroupControls();if(details.open)requestAnimationFrame(()=>positionClientAdvancedFilters(details))});
document.querySelectorAll('[data-client-filter-clear]').forEach(button=>button.onclick=()=>{const g=clientGroupControl(button.dataset.clientGroupCls||'regular');g.quickSearch='';g.statusFilter='all';g.filtersOpen=false;Object.keys(g.filters).forEach(key=>{g.filters[key]='';g.draftFilters[key]=''});rememberClientGroupControls();rerender()});
document.querySelectorAll('[data-client-sort-set]').forEach(b=>b.onclick=e=>{e.stopPropagation();const g=clientGroupControl(b.dataset.clientGroupCls||'regular');g.sortMode=b.dataset.clientSortSet;rememberClientGroupControls();rerender()});
document.querySelectorAll('[data-client-sort-mode]').forEach(b=>b.onclick=e=>{e.stopPropagation();const g=clientGroupControl(b.dataset.clientGroupCls||'regular');const mode=b.dataset.clientSortMode;if(g.sortMode===mode){g.sortDir=g.sortDir==='asc'?'desc':'asc'}else{g.sortMode=mode}rememberClientGroupControls();rerender()});
document.querySelectorAll('[data-client-sort-dir]').forEach(b=>b.onclick=e=>{e.stopPropagation();const g=clientGroupControl(b.dataset.clientGroupCls||'regular');g.sortDir=g.sortDir==='asc'?'desc':'asc';rememberClientGroupControls();rerender()});
document.querySelectorAll('[data-client-status-set]').forEach(b=>b.onclick=e=>{e.stopPropagation();const g=clientGroupControl(b.dataset.clientGroupCls||'regular');g.statusFilter=b.dataset.clientStatusSet;rememberClientGroupControls();rerender()});
document.querySelectorAll('[data-client-col-resize]').forEach(h=>{h.onpointerdown=startClientColumnResize;h.onpointerenter=()=>setClientSeparatorHover(h,true);h.onpointerleave=()=>{if(!document.body.classList.contains('client-resizing'))setClientSeparatorHover(h,false)}});
document.querySelectorAll('[data-client-col-drag]').forEach(h=>{h.ondragstart=startClientColumnDrag;h.ondragover=overClientColumnDrag;h.ondragleave=leaveClientColumnDrag;h.ondrop=dropClientColumn;h.ondragend=endClientColumnDrag});
}
window.addEventListener('keydown',e=>{if(e.key==='Escape'){closeGeoMap();closeClientChartModal();closeVersionModal();document.querySelectorAll('.client-dropdown.open').forEach(w=>{w.classList.remove('open');w.querySelector('[data-client-menu-toggle]')?.setAttribute('aria-expanded','false')})}});
document.addEventListener('click',e=>{if(e.target.closest&&e.target.closest('.client-dropdown'))return;document.querySelectorAll('.client-dropdown.open').forEach(x=>{x.classList.remove('open');x.querySelector('[data-client-menu-toggle]')?.setAttribute('aria-expanded','false')})});
window.addEventListener('resize',()=>{positionOpenClientDropdowns();scheduleStatsPanelAlign();scheduleAccessPanelAlign()});
document.addEventListener('scroll',()=>{positionOpenClientDropdowns();alignAccessPanelBorder()},true);
document.addEventListener('mousemove',e=>{const bar=e.target.closest&&e.target.closest('.client-chart.personal-usage .client-chart-bar');if(!bar)return;const tip=bar.querySelector('.client-chart-tip');if(!tip)return;const offset=9;const w=tip.offsetWidth||180;const h=tip.offsetHeight||86;let x=e.clientX+offset;let y=e.clientY-(h*.55);if(x+w+10>window.innerWidth)x=e.clientX-w-offset;if(y+h+10>window.innerHeight)y=window.innerHeight-h-10;tip.style.setProperty('--chart-tip-x',`${Math.max(8,x)}px`);tip.style.setProperty('--chart-tip-y',`${Math.max(8,y)}px`)});
function clientGraphPeriod(key){return (state.clientGraphPeriod&&state.clientGraphPeriod[key])||'week'}
function fmtBytesJs(bytes){bytes=Number(bytes||0);if(!Number.isFinite(bytes)||bytes<=0)return '0B';const units=['B','KB','MB','GB','TB'];let i=0;while(bytes>=1024&&i<units.length-1){bytes/=1024;i++}return `${bytes>=10||i===0?bytes.toFixed(0):bytes.toFixed(1)}${units[i]}`}
function durationUnits(){return {ru:['д','ч','м','с'],en:['d','h','m','s'],de:['T','Std','Min','Sek'],tr:['g','sa','dk','sn'],pl:['d','g','m','s']}[currentPanelLanguage]||['d','h','m','s']}
function fmtDurationJs(seconds){seconds=Number(seconds||0);const [du,hu,mu]=durationUnits();if(!Number.isFinite(seconds)||seconds<=0)return `0${mu}`;const days=Math.floor(seconds/86400);seconds%=86400;const hours=Math.floor(seconds/3600);seconds%=3600;const minutes=Math.floor(seconds/60);if(days)return `${days}${du} ${hours}${hu} ${minutes}${mu}`;if(hours)return `${hours}${hu} ${minutes}${mu}`;return `${minutes}${mu}`}
function fmtDurationLiveJs(seconds){seconds=Math.max(0,Math.floor(Number(seconds)||0));const [du,hu,mu,su]=durationUnits(),days=Math.floor(seconds/86400);seconds%=86400;const hours=Math.floor(seconds/3600);seconds%=3600;const minutes=Math.floor(seconds/60),sec=seconds%60;if(days)return `${days}${du} ${hours}${hu} ${minutes}${mu} ${sec}${su}`;if(hours)return `${hours}${hu} ${minutes}${mu} ${sec}${su}`;if(minutes)return `${minutes}${mu} ${sec}${su}`;return `${sec}${su}`}
function fmtUptimeJs(seconds){seconds=Math.max(0,Math.floor(Number(seconds)||0));const [du]=durationUnits(),days=Math.floor(seconds/86400);seconds%=86400;const hours=Math.floor(seconds/3600);seconds%=3600;const minutes=Math.floor(seconds/60),sec=seconds%60,clock=`${String(hours).padStart(2,'0')}:${String(minutes).padStart(2,'0')}:${String(sec).padStart(2,'0')}`;return days?`${days}${du} ${clock}`:clock}
function liveAttrs(seconds,online=true,mode='duration'){return `data-live-duration="${esc(Number(seconds||0))}" data-live-since="${Math.floor(Date.now()/1000)}" data-live-online="${online?'1':'0'}" data-live-mode="${esc(mode)}"`}
function tickLiveTimers(){const now=Date.now()/1000;document.querySelectorAll('[data-live-duration]').forEach(el=>{const base=Number(el.dataset.liveDuration||0);const since=Number(el.dataset.liveSince||now);const online=el.dataset.liveOnline==='1'&&(el.dataset.liveMode==='uptime'||!state.stats?.stale);const value=base+(online?Math.max(0,now-since):0);el.textContent=el.dataset.liveMode==='uptime'?fmtUptimeJs(value):fmtDurationLiveJs(value)});document.querySelectorAll('[data-live-seen]').forEach(el=>{const online=el.dataset.liveSeenOnline==='1';el.classList.toggle('online',online);liveSetText(el,relativeSeen(el.dataset.liveSeen,online))})}
function liveSetText(el,value){if(el&&el.textContent!==String(value))el.textContent=String(value)}
function liveSetTone(el,cls){if(!el)return;el.classList.remove('good','bad','warn');if(cls)el.classList.add(cls)}
function updateLiveStat(key,value,cls=''){document.querySelectorAll(`[data-live-stat="${key}"]`).forEach(el=>{liveSetText(el,value);liveSetTone(el,cls)})}
function updateLiveProxy(proxy,field,value){document.querySelectorAll('[data-live-proxy-field]').forEach(el=>{if(el.dataset.liveProxy===proxy&&el.dataset.liveProxyField===field)liveSetText(el,value)})}
function updateLiveClient(key,field,value){document.querySelectorAll('[data-live-client-field]').forEach(el=>{if(el.dataset.liveClient===key&&el.dataset.liveClientField===field)liveSetText(el,value)})}
function updateLiveClientDurations(s,access=null){
const durations=new Map(),history=new Map();
(s?.proxies||[]).forEach(proxy=>(proxy.clients||[]).forEach(client=>durations.set(`${proxy.username}|${client.ip}`,client)));
(access?.history||[]).forEach(client=>history.set(`${client.proxy||''}|${client.ip}`,client));
const now=Date.now()/1000;
document.querySelectorAll('[data-live-client-field="totalSeconds"]').forEach(el=>{
const key=el.dataset.liveClient,client=durations.get(key),seen=history.get(key);
let seconds,online;
if(seen&&seen.totalSeconds!==undefined){seconds=Number(seen.totalSeconds||0);online=!!seen.online}
else if(client){seconds=Number(client.totalSeconds||0);online=!!client.online}
else if(seen){const previous=Number(el.dataset.liveDuration||0),since=Number(el.dataset.liveSince||now),wasOnline=el.dataset.liveOnline==='1';seconds=previous+(wasOnline?Math.max(0,now-since):0);online=!!seen.online}
else return;
el.dataset.liveDuration=String(seconds);el.dataset.liveSince=String(now);el.dataset.liveOnline=online?'1':'0';
liveSetText(el,fmtDurationLiveJs(seconds));
})
}
function statsClientSignature(s){return (s&&s.proxies||[]).flatMap(p=>(p.clients||[]).map(c=>[p.username,c.ip,c.favorite?'1':'0',c.allowed?'1':'0',c.blocked?'1':'0',c.geo||'',Number.isFinite(Number(c.lat))?'1':'0',Number.isFinite(Number(c.lon))?'1':'0'].join('|'))).sort().join('||')}
function statsProxySignature(s){return (s&&s.proxies||[]).map(p=>[p.username,p.enabled?'1':'0',p.primary?'1':'0',p.accessMode||'block',p.note||''].join('|')).sort().join('||')}
function usersNeedFullRender(prev,next){if(!prev)return true;if(statsProxySignature(prev)!==statsProxySignature(next))return true;return statsClientSignature(prev)!==statsClientSignature(next)}
function updateStatsLiveDom(s){if(!s)return;updateTopService(s);updateLiveStat('service',s.running?'Активен':'Остановлен',s.running?'good':'bad');updateLiveStat('active',s.active??'—','good');updateLiveStat('max',s.max||0,'warn');updateLiveStat('trafficTotal',s.trafficTotalHuman||'0B');updateLiveStat('trafficMonth',s.trafficMonthHuman||'0B');updateLiveStat('trafficWeek',s.trafficWeekHuman||'0B');updateLiveStat('trafficDay',s.trafficDayHuman||'0B','good');document.querySelectorAll('[data-live-stat=\"uptime\"]').forEach(el=>{el.dataset.liveDuration=String(Number(s.uptimeSeconds||0));el.dataset.liveSince=String(Math.floor(Date.now()/1000));el.dataset.liveOnline=s.running?'1':'0';});if(state.versionInfo&&state.versionInfo.telemt)state.versionInfo.telemt.running=!!s.running;(s.proxies||[]).forEach(p=>{updateLiveProxy(p.username,'tabMeta',`${p.online||0} онлайн`);updateLiveProxy(p.username,'online',p.online||0);updateLiveProxy(p.username,'dayTraffic',p.dayTrafficHuman||'0B');updateLiveProxy(p.username,'unassignedTraffic',p.unassignedTrafficHuman||'0B');(p.clients||[]).forEach(c=>{const key=`${p.username}|${c.ip}`;updateLiveClient(key,'totalTraffic',c.totalTrafficHuman||'0B');updateLiveClient(key,'monthTraffic',c.monthTrafficHuman||'0B');updateLiveClient(key,'weekTraffic',c.weekTrafficHuman||'0B');updateLiveClient(key,'dayTraffic',c.dayTrafficHuman||'0B');document.querySelectorAll('[data-client-row]').forEach(row=>{if(row.dataset.clientRow===key&&!row.classList.contains('blocked')){row.classList.toggle('online',!!c.online);row.classList.toggle('offline',!c.online)}});document.querySelectorAll('[data-live-seen]').forEach(el=>{if(el.dataset.liveClient===key){el.dataset.liveSeen=String(Number(c.lastSeen||0));el.dataset.liveSeenOnline=c.online?'1':'0';el.classList.toggle('online',!!c.online);liveSetText(el,relativeSeen(c.lastSeen,c.online))}})})})}
const updateStatsLiveDomBase=updateStatsLiveDom;updateStatsLiveDom=function(s){updateStatsLiveDomBase(s);if(!s)return;updateLiveStat('connectProfileName',s.connectProfileName||panelText('Стандарт'));updateLiveStat('connectProfileRemaining',profileRemainingText(s));updateLiveStat('connectProfileUniqueVisitors',panelNumber(s.connectProfileUniqueVisitors));updateLiveStat('connectProfileViews',panelNumber(s.connectProfileViews));updateLiveStat('connectGlobalPeriod',marketingPeriodText(s));updateLiveStat('connectUniqueVisitors',panelNumber(s.connectUniqueVisitors));updateLiveStat('connectTotalViews',panelNumber(s.connectTotalViews))};

function syncPagedClientRows(s){const active=new Set((s?.activeClients||[]).map(item=>`${item.proxy||''}|${item.ip||''}`)),now=Date.now()/1000;for(const proxy of s?.proxies||[]){const groups=state.clientPages?.[proxy.username];if(!groups)continue;for(const cls of ['favorite','regular']){const page=groups[cls];if(!page)continue;const control=clientGroupControl(cls),hasFilter=!!String(control.quickSearch||'').trim()||control.statusFilter!=='all'||Object.values(control.filters||{}).some(value=>String(value||'').trim());if(!hasFilter)page.online=Number(cls==='favorite'?proxy.favoriteOnlineCount:proxy.regularOnlineCount)||0;for(const item of page.items||[]){const key=`${proxy.username}|${item.ip}`,wasOnline=!!item.online,isOnline=active.has(key);item.online=isOnline;const row=[...document.querySelectorAll('[data-client-row]')].find(node=>node.dataset.clientRow===key);if(!row)continue;if(!row.classList.contains('blocked')){row.classList.toggle('online',isOnline);row.classList.toggle('offline',!isOnline)}const seen=row.querySelector('[data-live-client-field="seen"]');if(seen){seen.dataset.liveSeenOnline=isOnline?'1':'0';seen.classList.toggle('online',isOnline);if(isOnline&&!wasOnline)seen.dataset.liveSeen=String(now);liveSetText(seen,relativeSeen(seen.dataset.liveSeen,isOnline))}const duration=row.querySelector('[data-live-client-field="totalSeconds"]');if(duration&&wasOnline!==isOnline){const base=Number(duration.dataset.liveDuration||item.totalSeconds||0),since=Number(duration.dataset.liveSince||now),settled=wasOnline?base+Math.max(0,now-since):base;duration.dataset.liveDuration=String(settled);duration.dataset.liveSince=String(now);duration.dataset.liveOnline=isOnline?'1':'0';item.totalSeconds=settled;liveSetText(duration,fmtDurationLiveJs(settled))}}}}}
function accessStructureSignature(access){const signatureRows=items=>(items||[]).map(item=>[item.proxy||'',item.ip||item.entry||'',item.favorite?'1':'0',item.blocked?'1':'0',item.allowed?'1':'0',item.geo||'',item.provider||'',item.note||''].join('|')).sort();return JSON.stringify({historyTotal:access?.historyTotal,favoriteHistoryTotal:access?.favoriteHistoryTotal,historyPage:access?.historyPage,historyGroup:access?.historyGroup,botCleanupCandidateCount:access?.botCleanupCandidateCount,history:signatureRows(access?.history),blocked:signatureRows(access?.blockedEntries),allowed:signatureRows(access?.allowedEntries)})}
function updateAccessLiveDom(s,access){
if(!access)return;
const online=Number.isFinite(Number(access.online))?Number(access.online):(s?.proxies||[]).reduce((total,proxy)=>total+Number(proxy.online||0),0);
updateLiveStat('accessOnline',online,'good');
const currentHistory=new Map((access.history||[]).map(item=>[`${item.proxy||''}|${item.ip}`,item]));
document.querySelectorAll('[data-access-client-row]').forEach(row=>{
const key=row.dataset.accessClientRow,item=currentHistory.get(key);
if(!item)return;
const isOnline=!!item.online;
if(!row.classList.contains('blocked')){row.classList.toggle('online',isOnline);row.classList.toggle('offline',!isOnline)}
const seen=row.querySelector('[data-live-client-field="seen"]');
if(seen){seen.dataset.liveSeen=String(Number(item.lastSeen||0));seen.dataset.liveSeenOnline=isOnline?'1':'0';seen.classList.toggle('online',isOnline);liveSetText(seen,relativeSeen(item.lastSeen,isOnline))}
const day=row.querySelector('[data-live-client-field="dayTraffic"]'),total=row.querySelector('[data-live-client-field="totalTraffic"]');
if(day)liveSetText(day,fmtBytesJs(item.dayTraffic||0));
if(total)liveSetText(total,fmtBytesJs(item.totalTraffic||0));
});
const history=accessTableItems(access.history||[]);
for(const group of ['favorite','regular']){
const items=group==='favorite'?history.filter(item=>item.favorite):history.filter(item=>!item.favorite);
const total=group==='favorite'?Number(access.favoriteHistoryTotal||0):Math.max(0,Number(access.historyTotal||0)-Number(access.favoriteHistoryTotal||0));
const onlineCount=group==='favorite'?Number(access.favoriteOnline||0):Number(access.regularOnline||0);
const meta=document.querySelector(`[data-live-access-group="${group}"]`);
if(meta)liveSetText(meta,`Всего: ${access.historyGroups?.[group]?.total??total} · Онлайн: ${access.historyGroups?.[group]?.online??onlineCount}`)
}
}
async function refreshStatsLive(force=false){
const now=Date.now();
const liveDataTabs=['stats','users','access'];
if(!liveDataTabs.includes(state.tab)){
if(state.statsLiveBusy||!force&&now-(state.headerPingLast||0)<10000)return;
state.headerPingLast=now;state.statsLiveBusy=true;
try{const ping=await api('/api/service/ping');state.statsRefreshError='';state.stats={...(state.stats||{}),...ping};updateTopService(state.stats)}catch(e){state.statsRefreshError=e.message||'ошибка связи';updateTopService(state.stats)}finally{state.statsLiveBusy=false}
return
}
if(state.statsLiveBusy)return;
if(!force&&now-(state.statsLiveLast||0)<2500)return;
state.statsLiveLast=now;state.statsLiveBusy=true;
try{
const previous=state.stats;
const previousAccessSignature=accessStructureSignature(state.access);
const statsResponse=await api('/api/stats/live');
state.statsRefreshError='';
let accessResponse=null;
if(state.tab==='access'){try{const path=accessApiPath(),id=accessRequest;accessResponse=await api(path);if(id!==accessRequest||path!==accessApiPath()||accessResponse.snapshotId&&statsResponse.snapshotId&&accessResponse.snapshotId!==statsResponse.snapshotId)return}catch(e){state.statsRefreshError='Не удалось обновить доступы: '+(e.message||'ошибка связи')}}
const s=applyPendingProxyStates(statsResponse);
const hasFreshAccess=state.tab==='access'&&!!accessResponse&&!document.activeElement?.closest('.access-panel');
if(hasFreshAccess)state.access=accessResponse;
const accessStructureChanged=state.tab==='access'&&previousAccessSignature!==accessStructureSignature(state.access);
const shouldRender=state.tab==='users'&&usersNeedFullRender(previous,s);
state.stats=s;state.connectUrl=s.connectUrl||state.connectUrl;updateDomainButton();syncPagedClientRows(s);
if(shouldRender&&!document.activeElement?.closest('.client-groups')){renderUsersFromState();return}
updateStatsLiveDom(s);updateLiveClientDurations(s,hasFreshAccess?state.access:null);
if(state.tab==='access'){
if(hasFreshAccess)updateAccessLiveDom(s,state.access);
else updateLiveStat('accessOnline',(s?.proxies||[]).reduce((total,proxy)=>total+Number(proxy.online||0),0),'good');
if(accessStructureChanged&&!document.activeElement?.closest('.access-panel'))renderAccessFromState();
}else if(state.tab==='users')scheduleStatsPanelAlign();
}catch(e){state.statsRefreshError=e.message||'ошибка связи';updateTopService(state.stats)}finally{state.statsLiveBusy=false}
}
const refreshStatsLiveCore=refreshStatsLive;refreshStatsLive=async function(force=false){if(state.proxyMutationBusy)return;return refreshStatsLiveCore(force)};
function statsClientRow(proxy,c){
const key=`${proxy.username}|${c.ip}`;
const status=clientStatus(c),geo=geoParts(c),lat=Number(c.lat),lon=Number(c.lon),hasMap=Number.isFinite(lat)&&Number.isFinite(lon);
const mapItem=hasMap?`<button class="client-menu-item" data-client-map data-ip="${esc(c.ip)}" data-geo="${esc(c.geo||'Геолокация неизвестна')}" data-lat="${esc(lat)}" data-lon="${esc(lon)}" type="button" role="menuitem">${iconSvg('map-pin')}<span>Показать на карте</span></button>`:`<button class="client-menu-item" disabled type="button" role="menuitem">${iconSvg('map-pin')}<span>Координаты пока не получены</span></button>`;
const chartItem=`<button class="client-menu-item" data-client-chart data-proxy="${esc(proxy.username)}" data-ip="${esc(c.ip)}" type="button" role="menuitem">${iconSvg('chart')}<span>График пользователя</span></button>`;
const moreControl=`<div class="client-dropdown client-action-menu"><button class="icon-action more" data-client-menu-toggle type="button" title="Дополнительные действия" aria-label="Дополнительные действия" aria-haspopup="menu" aria-expanded="false">${iconSvg('more')}</button><div class="client-menu client-action-menu-items" role="menu">${mapItem}${chartItem}</div></div>`;
const favoriteButton=`<button class="icon-action star ${c.favorite?'filled':''}" data-client-favorite data-proxy="${esc(proxy.username)}" data-ip="${esc(c.ip)}" data-favorite="${c.favorite?'0':'1'}" type="button" title="${c.favorite?'Убрать из избранного':'Добавить в избранное'}" aria-label="${c.favorite?'Убрать из избранного':'Добавить в избранное'}">${iconSvg('star',c.favorite)}</button>`;
const allowButton=`<button class="icon-action allow ${c.allowed?'active':''}" data-client-allow data-proxy="${esc(proxy.username)}" data-ip="${esc(c.ip)}" data-allowed="${c.allowed?'0':'1'}" type="button" title="${c.allowed?'Убрать из разрешённых':'Добавить в разрешённые'}" aria-label="${c.allowed?'Убрать из разрешённых':'Добавить в разрешённые'}">${iconSvg('check')}</button>`;
const blockButton=`<button class="icon-action ${c.blocked?'unblock':'block'}" data-client-block data-ip="${esc(c.ip)}" data-blocked="${c.blocked?'0':'1'}" type="button" title="${c.blocked?'Разблокировать':'Заблокировать'}" aria-label="${c.blocked?'Разблокировать':'Заблокировать'}">${iconSvg(c.blocked?'unlock':'ban')}</button>`;
const cells={ip:`<div class="client-ip" data-mobile-label="IP-адрес">${esc(c.ip)}</div>`,provider:`<div class="client-cell provider-value" data-mobile-label="Провайдер" title="${esc(c.provider||'—')}" tabindex="0" aria-label="Провайдер: ${esc(c.provider||'неизвестен')}"><span>${esc(c.provider||'—')}</span></div>`,country:`<div class="client-cell" data-mobile-label="Страна">${esc(geo.country)}</div>`,region:`<div class="client-cell" data-mobile-label="Регион">${esc(geo.region)}</div>`,city:`<div class="client-cell" data-mobile-label="Город">${esc(geo.city)}</div>`,activeSince:`<div class="client-cell client-status-text ${c.online?'online':''}" data-mobile-label="Статус" data-live-client="${esc(key)}" data-live-client-field="seen" data-live-seen="${esc(Number(c.lastSeen||0))}" data-live-seen-online="${c.online?'1':'0'}">${esc(relativeSeen(c.lastSeen,c.online))}</div>`,dayTraffic:`<div class="stats-proxy-num" data-mobile-label="Трафик за сутки" data-live-client="${esc(key)}" data-live-client-field="dayTraffic">${esc(c.dayTrafficHuman||'0B')}</div>`,totalTraffic:`<div class="stats-proxy-num" data-mobile-label="Сумма трафика" data-live-client="${esc(key)}" data-live-client-field="totalTraffic">${esc(c.totalTrafficHuman||'0B')}</div>`,totalSeconds:`<div class="stats-proxy-num" data-mobile-label="Сумма времени" title="Накопленное время по сессиям; текущая сессия обновляется в реальном времени." data-live-client="${esc(key)}" data-live-client-field="totalSeconds" ${liveAttrs(c.totalSeconds,c.online,'duration')}>${esc(fmtDurationLiveJs(c.totalSeconds))}</div>`,actions:`<div class="client-actions">${favoriteButton}${allowButton}${blockButton}${moreControl}</div>`};
return `<article class="client-row ${status}" data-client-row="${esc(key)}">${(state.clientColumnOrder||clientColumnKeys).map(k=>cells[k]||'').join('')}</article>`;
}
function clientGroup(title,clients,cls,proxy,emptyText='',meta={}){if(!clients.length&&!emptyText)return '';const key=clientGroupKey(proxy,cls);const collapsed=isClientGroupCollapsed(proxy,cls);const body=clients.length?clients.map(c=>statsClientRow(proxy,c)).join(''):`<div class="client-empty">${esc(emptyText)}</div>`;const total=Number(meta.total||0),online=Number(meta.online||0),page=Number(meta.page||1),pages=Number(meta.pages||1),pageSize=Number(meta.pageSize||100),start=total?(page-1)*pageSize+1:0,end=Math.min(page*pageSize,total);const pager=pages>1?`<nav class="client-pagination" aria-label="Страницы ${esc(title)}"><span>Показаны ${start}–${end} из ${total}</span><div><button class="btn" data-client-page="${esc(cls)}" data-proxy="${esc(proxy.username)}" data-page="${page-1}" type="button" ${page<=1?'disabled':''}>Назад</button><span>Страница ${page} из ${pages}</span><button class="btn" data-client-page="${esc(cls)}" data-proxy="${esc(proxy.username)}" data-page="${page+1}" type="button" ${page>=pages?'disabled':''}>Вперёд</button></div></nav>`:'';return `<section class="client-group ${cls} ${collapsed?'collapsed':''}" data-client-group="${esc(key)}"><button class="client-group-title ${cls}" data-client-group-toggle="${esc(key)}" type="button" aria-expanded="${collapsed?'false':'true'}"><span class="client-group-indicator"></span><span>${esc(title)}</span><span class="client-group-meta">Всего: ${esc(total)} · Онлайн: ${esc(online)}</span></button><div class="client-group-wrap ${collapsed?'':'open'}"><div class="client-group-inner">${clientSortControls(cls)}${body}${pager}</div></div></section>`}
function bindClientGroupToggleEvents(){document.querySelectorAll('[data-client-group-toggle]').forEach(b=>b.onclick=e=>{e.stopPropagation();const key=b.dataset.clientGroupToggle;const group=b.closest('.client-group');const wrap=group&&group.querySelector('.client-group-wrap');const next=!state.clientGroupCollapsed[key];if(next)state.clientGroupCollapsed[key]=true;else delete state.clientGroupCollapsed[key];rememberClientGroupCollapsed();if(group)group.classList.toggle('collapsed',next);if(wrap)wrap.classList.toggle('open',!next);b.setAttribute('aria-expanded',next?'false':'true')})}
function statsClientRows(proxy){
const rawClients=proxy.clients||[];
const favoritesRaw=rawClients.filter(c=>c.favorite);
const regularRaw=rawClients.filter(c=>!c.favorite);
const pages=state.clientPages?.[proxy.username]||{},favoritePage=pages.favorite,regularPage=pages.regular;
const favorites=favoritePage?favoritePage.items:sortedClients(filteredClients(favoritesRaw,'favorite'),'favorite');
const regular=regularPage?regularPage.items:sortedClients(filteredClients(regularRaw,'regular'),'regular');
const total=Number(proxy.clientCount??rawClients.length);
const favoriteTotal=Number(proxy.favoriteClientCount??favoritesRaw.length);
const regularTotal=Number(proxy.regularClientCount??Math.max(0,total-favoriteTotal));
const favoriteOnline=Number(proxy.favoriteOnlineCount??favoritesRaw.filter(c=>c.online).length);
const regularOnline=Number(proxy.regularOnlineCount??regularRaw.filter(c=>c.online).length);
const favCount=Number(favoritePage?.total??favoriteTotal),regCount=Number(regularPage?.total??regularTotal);
const favEmpty=!favoriteTotal?'Избранных пользователей пока нет':favoritePage?(favoritePage.total?'Нет записей на этой странице':'Нет совпадений по заданным фильтрам'):(favoritesRaw.length?'Нет избранных пользователей с выбранными фильтрами':(favoriteTotal?'Записи доступны на следующих страницах':'Избранных пользователей пока нет'));
const regEmpty=!regularTotal?'Пользователей пока нет':regularPage?(regularPage.total?'Нет записей на этой странице':'Нет совпадений по заданным фильтрам'):(regularRaw.length?'Нет пользователей с выбранными фильтрами':(regularTotal?'Записи доступны на следующих страницах':'Пользователей пока нет'));
const favoriteGroup=(favoriteTotal||favoritePage)?clientGroup('Избранные',favorites,'favorite',proxy,favEmpty,{total:favCount,online:Number(favoritePage?.online??favoriteOnline),page:favoritePage?.page,pages:favoritePage?.pages,pageSize:favoritePage?.pageSize}):'';
return '<div class="client-groups" style="'+esc(clientGridStyle())+'">'+favoriteGroup+clientGroup('Пользователи',regular,'regular',proxy,regEmpty,{total:regCount,online:Number(regularPage?.online??regularOnline),page:regularPage?.page,pages:regularPage?.pages,pageSize:regularPage?.pageSize})+'</div>';
}


async function loadStatsClientPage(proxyName,cls,page=1,redraw=true){
const requestKey=proxyName+'|'+cls,requestId=Number(state.clientPageRequests[requestKey]||0)+1;state.clientPageRequests[requestKey]=requestId;const control=clientGroupControl(cls),params=new URLSearchParams({proxy:proxyName,group:cls,page:String(page),q:control.quickSearch||'',status:control.statusFilter||'all',sort:control.sortMode||'activeSince',dir:control.sortDir||'desc'});
Object.entries(control.filters||{}).forEach(([key,value])=>params.set('filter_'+key,String(value||'')));
if(redraw&&state.clientPages[proxyName]?.[cls]?.snapshotId)params.set('snapshotId',state.clientPages[proxyName][cls].snapshotId)
let result
try{result=await api('/api/stats/clients?'+params.toString())}
catch(e){if(e.status===409&&confirm('Данные изменились. Обновить результаты?'))return reloadFilteredStatsClientPages();throw e}
if(state.clientPageRequests[requestKey]!==requestId)return result;if(!state.clientPages[proxyName])state.clientPages[proxyName]={};state.clientPages[proxyName][cls]=result;
if(redraw&&state.tab==='users'&&state.activeStatsProxy===proxyName)renderUsersFromState();
return result
}
async function loadActiveStatsClientPages(reset=false,redraw=true){const proxy=activeStatsProxy();if(!proxy)return;const pages=state.clientPages[proxy.username]||{};if(reset){for(const cls of ['favorite','regular'])if(pages[cls])pages[cls].page=1}try{await Promise.all(['favorite','regular'].map(cls=>loadStatsClientPage(proxy.username,cls,pages[cls]?.page||1,false)));if(redraw&&state.tab==='users')renderUsersFromState()}catch(err){notify('Не удалось загрузить историю подключений: '+err.message,'bad')}}
function reloadFilteredStatsClientPages(){return loadActiveStatsClientPages(true,true)}
function activeStatsProxy(){return ((state.stats&&state.stats.proxies)||[]).find(proxy=>proxy.username===state.activeStatsProxy)||null}
async function refreshUsersAfterProxyAction(preferred='',generation=null){
const s=applyPendingProxyStates(await api(`/api/stats?fresh=1&_=${Date.now()}`));if(generation!==null&&generation!==state.proxyMutationGeneration)return null;state.stats=s;state.connectUrl=s.connectUrl||state.connectUrl;const proxies=s.proxies||[];
if(preferred&&proxies.some(proxy=>proxy.username===preferred))state.activeStatsProxy=preferred;else if(!proxies.some(proxy=>proxy.username===state.activeStatsProxy))state.activeStatsProxy=(proxies.find(proxy=>proxy.primary)||proxies[0]||{}).username||'';
rememberStatsProxy();updateDomainButton();if(state.tab==='users')renderUsersFromState();else updateTopService(s);return s
}
function renderOptimisticProxyState(preferred=''){const proxies=(state.stats&&state.stats.proxies)||[];if(preferred&&proxies.some(proxy=>proxy.username===preferred))state.activeStatsProxy=preferred;else if(!proxies.some(proxy=>proxy.username===state.activeStatsProxy))state.activeStatsProxy=(proxies.find(proxy=>proxy.primary)||proxies[0]||{}).username||'';rememberStatsProxy();if(state.tab==='users')renderUsersFromState();else updateTopService(state.stats)}
function markProxyPending(proxy,delta){if(!proxy)return;proxy._pendingMutations=Math.max(0,Number(proxy._pendingMutations||0)+Number(delta||0));if(!proxy._pendingMutations)delete proxy._pendingMutations}
function mergeSettingsProxy(proxy,settings,username){const saved=(settings&&settings.users||[]).find(user=>user.username===username);if(!proxy||!saved)return;['note','enabled','displayUrl','tgUrl','connectUrl'].forEach(key=>{if(saved[key]!==undefined)proxy[key]=saved[key]})}
function queueProxyMutation(task,onSuccess,onError){state.proxyMutationPending=Number(state.proxyMutationPending||0)+1;state.proxyMutationBusy=true;++state.proxyMutationGeneration;const execute=state.proxyMutationQueue.then(()=>task(),()=>task());const handled=execute.then(result=>{try{onSuccess?.(result)}catch(error){console.error(error)}return true},error=>{try{onError?.(error)}catch(handlerError){console.error(handlerError)}return false});state.proxyMutationQueue=handled;handled.finally(async()=>{state.proxyMutationPending=Math.max(0,Number(state.proxyMutationPending||0)-1);if(state.proxyMutationPending)return;const reconcileGeneration=state.proxyMutationGeneration;try{await refreshUsersAfterProxyAction(state.activeStatsProxy,reconcileGeneration)}catch(error){console.warn('Proxy state refresh failed',error)}finally{if(!state.proxyMutationPending&&reconcileGeneration===state.proxyMutationGeneration){state.proxyMutationBusy=false;refreshVersionState(true)}}});return handled}
function proxyEditorDialog(proxy=null){
document.getElementById('proxyEditorDialog')?.remove();const editing=!!proxy,primaryLocked=!!proxy?.primary,wrap=document.createElement('div');wrap.className='rich-dialog-backdrop';wrap.id='proxyEditorDialog';wrap.innerHTML=`<form class="rich-dialog proxy-editor-dialog" aria-labelledby="proxyEditorTitle"><div class="proxy-editor-head"><h3 id="proxyEditorTitle">${editing?'Редактировать прокси':'Новый прокси'}</h3><p>${editing?'Измените название, комментарий или секрет выбранного прокси.':'Новый прокси будет запущен сразу после создания.'}</p></div><div class="proxy-editor-body"><label class="field"><span class="field-label">Название прокси</span><input class="input" name="username" maxlength="48" value="${esc(proxy?.username||'')}" placeholder="Например, Основной прокси" autocomplete="off" required></label><label class="field"><span class="field-label">Комментарий</span><textarea class="input" name="note" maxlength="500" placeholder="Краткое описание прокси">${esc(proxy?.note||'')}</textarea></label><label class="field"><span class="field-label">Секрет</span><input class="input" name="secret" type="text" value="" placeholder="${editing?'Оставьте пустым, чтобы сохранить прежний':'Введите секрет или оставьте пустым для генерации'}" autocomplete="off" spellcheck="false"></label><p class="proxy-editor-hint">Поддерживается секрет 32 hex или Fake TLS в формате ee...</p><label class="proxy-editor-primary"><input name="primary" type="checkbox" ${proxy?.primary?'checked':''} ${primaryLocked?'disabled':''}><span><strong>Основной</strong><small>${primaryLocked?'Этот прокси уже назначен основным.':'Использовать его для основной страницы подключения.'}</small></span></label><div class="proxy-editor-error" role="alert"></div><div class="proxy-editor-actions"><button class="btn" data-proxy-editor-cancel type="button">Отмена</button><button class="btn primary" type="submit">${editing?'Сохранить':'Добавить'}</button></div></div></form>`;document.body.appendChild(wrap);
const form=wrap.querySelector('form'),submit=form.querySelector('button[type="submit"]'),error=form.querySelector('.proxy-editor-error');let saving=false;const showError=message=>{error.textContent=message;error.classList.add('show')},close=()=>{if(saving)return;wrap.remove();document.removeEventListener('keydown',onKey)},onKey=event=>{if(event.key==='Escape')close()};document.addEventListener('keydown',onKey);wrap.addEventListener('mousedown',event=>{if(event.target===wrap)close()});form.querySelector('[data-proxy-editor-cancel]').onclick=close;
form.onsubmit=async event=>{event.preventDefault();error.classList.remove('show');const fd=new FormData(form),username=String(fd.get('username')||'').replace(/\s+/g,' ').trim(),note=String(fd.get('note')||'').trim(),secret=String(fd.get('secret')||'').trim(),makePrimary=primaryLocked||fd.get('primary')==='on',existing=proxy?.username||'',proxies=(state.stats&&state.stats.proxies)||[];if(!username){showError('Введите название прокси');return}if(username.length>48){showError('Название должно содержать не больше 48 символов');return}if(proxies.some(item=>item.username===username&&item.username!==existing)){showError('Прокси с таким названием уже существует');return}if(editing&&secret&&!await richConfirmDialog('Изменить секрет прокси?',`Старая ссылка «${existing}» перестанет работать. Пользователям нужно будет добавить новую ссылку.`,'Изменить секрет',true))return;const primarySnapshot=proxies.map(item=>[item.username,!!item.primary]),index=editing?proxies.findIndex(item=>item===proxy||item.username===existing):-1,previous=editing&&index>=0?{...proxies[index]}:null,target=editing&&index>=0?proxies[index]:{username,note,enabled:true,primary:false,displayUrl:'',tgUrl:'',online:0,totalTraffic:0,totalTrafficHuman:'0B',dayTraffic:0,dayTrafficHuman:'0B',uptime:state.stats?.uptime||'—',uptimeSeconds:Number(state.stats?.uptimeSeconds||0),clients:[]};if(!editing)proxies.push(target);target.username=username;target.note=note;target.enabled=editing?!!target.enabled:true;if(makePrimary){proxies.forEach(item=>item.primary=item===target)}markProxyPending(target,1);renderOptimisticProxyState(username);saving=true;setButtonLoading(submit,true);await nextUiPaint();queueProxyMutation(async()=>{const result=await post('/api/settings/user/upsert',{existing:editing?existing:undefined,username,note,secret,enabled:target.enabled,keepSecretIfEmpty:editing});if(makePrimary&&!primaryLocked)await post('/api/settings/user/primary',{username});return result},result=>{if(result?.settings)state.settings=result.settings;mergeSettingsProxy(target,result?.settings,username);markProxyPending(target,-1);renderOptimisticProxyState(username);notify(editing?'Прокси обновлён':'Прокси добавлен');saving=false;close()},err=>{saving=false;setButtonLoading(submit,false);if(editing){const currentIndex=proxies.findIndex(item=>item===target||item.username===username);if(currentIndex>=0)proxies.splice(currentIndex,1,previous);else proxies.splice(Math.max(0,index),0,previous)}else{const currentIndex=proxies.findIndex(item=>item===target||item.username===username);if(currentIndex>=0)proxies.splice(currentIndex,1)}primarySnapshot.forEach(([name,value])=>{const item=proxies.find(candidate=>candidate.username===name);if(item)item.primary=value});renderOptimisticProxyState(editing?existing:'');if(wrap.isConnected){showError(err.message);setButtonLoading(submit,false)}else notify(err.message,'bad')})};
translatePanel(wrap);setTimeout(()=>form.elements.username.focus({preventScroll:true}),30)
}
async function regenerateStatsProxy(username){if(!await richConfirmDialog('Обновить секрет',`Текущая ссылка прокси «${username}» перестанет работать.`,'Обновить'))return;const proxy=((state.stats&&state.stats.proxies)||[]).find(item=>item.username===username);markProxyPending(proxy,1);renderOptimisticProxyState(username);queueProxyMutation(()=>post('/api/settings/user/regenerate',{username}),result=>{if(result?.settings)state.settings=result.settings;mergeSettingsProxy(proxy,result?.settings,username);markProxyPending(proxy,-1);renderOptimisticProxyState(username);notify('Секрет обновлён')},err=>{markProxyPending(proxy,-1);renderOptimisticProxyState(username);notify(err.message,'bad')})}
async function deleteStatsProxy(username){if(((state.stats&&state.stats.proxies)||[]).length<=1)return notify('Нельзя удалить последний прокси','bad');if(!await richConfirmDialog('Удалить прокси',`Прокси «${username}» и его ссылка будут удалены. Действие нельзя отменить.`,'Удалить',true))return;const proxies=(state.stats&&state.stats.proxies)||[];if(proxies.length<=1)return notify('Нельзя удалить последний прокси','bad');const index=proxies.findIndex(proxy=>proxy.username===username),removed=index>=0?proxies[index]:null,primarySnapshot=proxies.map(item=>[item.username,!!item.primary]);if(!removed)return;proxies.splice(index,1);if(removed.primary&&proxies.length){proxies.forEach((item,itemIndex)=>item.primary=itemIndex===0)}const next=(proxies.find(proxy=>proxy.primary)||proxies[0]||{}).username||'';renderOptimisticProxyState(next);queueProxyMutation(()=>post('/api/settings/user/delete',{username}),result=>{if(state.settings?.users)state.settings.users=state.settings.users.filter(user=>user.username!==username);notify('Прокси удалён')},err=>{proxies.splice(Math.min(index,proxies.length),0,removed);primarySnapshot.forEach(([name,value])=>{const item=proxies.find(candidate=>candidate.username===name);if(item)item.primary=value});renderOptimisticProxyState(username);notify(err.message,'bad')})}
function makeStatsProxyPrimary(username){const proxies=(state.stats&&state.stats.proxies)||[],target=proxies.find(item=>item.username===username);if(!target||target.primary)return;const snapshot=proxies.map(item=>[item.username,!!item.primary]);proxies.forEach(item=>item.primary=item===target);markProxyPending(target,1);renderOptimisticProxyState(username);queueProxyMutation(()=>post('/api/settings/user/primary',{username}),()=>{markProxyPending(target,-1);renderOptimisticProxyState(username);notify('Основной прокси изменён')},err=>{snapshot.forEach(([name,value])=>{const item=proxies.find(candidate=>candidate.username===name);if(item)item.primary=value});markProxyPending(target,-1);renderOptimisticProxyState(username);notify(err.message,'bad')})}
function toggleStatsProxy(username,start){const proxy=((state.stats&&state.stats.proxies)||[]).find(item=>item.username===username);if(!proxy)return;const previous=!!proxy.enabled;setProxyEnabledOptimistic(username,start);markProxyPending(proxy,1);renderOptimisticProxyState(username);queueProxyMutation(()=>post('/api/settings/users/bulk',{action:start?'start':'stop',usernames:[username]}),()=>{clearPendingProxyStates([username],8000);markProxyPending(proxy,-1);renderOptimisticProxyState(username);notify(start?'Сервер запущен':'Сервер остановлен')},err=>{clearPendingProxyStates([username]);proxy.enabled=previous;markProxyPending(proxy,-1);renderOptimisticProxyState(username);notify(err.message,'bad')})}
function statsProxyList(proxies){
const addTab='<button class="stats-tab stats-tab-add" data-stat-proxy-add type="button" title="Добавить прокси" aria-label="Добавить прокси"><span class="stats-tab-add-mark" aria-hidden="true">+</span></button>';
if(!proxies.length)return `<div class="stats-tabs" role="tablist">${addTab}</div><div class="empty">Прокси ещё не созданы</div>`;
if(!proxies.some(p=>p.username===state.activeStatsProxy)){state.activeStatsProxy=(proxies.find(p=>p.primary)||proxies[0]).username;rememberStatsProxy()}
const active=proxies.find(p=>p.username===state.activeStatsProxy)||proxies[0];
const link=active.username;
const controlTitle=active.enabled?'Остановить прокси':'Запустить прокси';
const primaryTitle=active.primary?'Основной прокси':'Назначить основным';
const deleteTitle=proxies.length<=1?'Нельзя удалить последний прокси':'Удалить прокси';
const activeClients=active.clients||[];
const blockedClients=Number(active.blockedCount??activeClients.filter(c=>c.blocked).length);const clientCount=Number(active.clientCount??activeClients.length);
const accessMode=active.accessMode==='allow'?'allow':'block';
const accessSwitch=`<div class="proxy-access-mode ${active._accessPending?'pending':''}" role="radiogroup" aria-label="Доступ к прокси"><button class="${accessMode==='block'?'active':''}" data-proxy-access-mode="block" data-proxy="${esc(active.username)}" type="button" role="radio" aria-checked="${accessMode==='block'?'true':'false'}" ${active._accessPending?'disabled':''}>Для всех</button><button class="${accessMode==='allow'?'active':''}" data-proxy-access-mode="allow" data-proxy="${esc(active.username)}" type="button" role="radio" aria-checked="${accessMode==='allow'?'true':'false'}" ${active._accessPending?'disabled':''}>Для разрешённых</button></div>`;
const tabs=proxies.map(p=>`<button class="stats-tab ${p.primary?'primary':''} ${p.enabled?'enabled':'disabled'} ${p._pendingMutations?'pending':''} ${p.username===active.username?'active':''}" data-stat-proxy-tab="${esc(p.username)}" type="button" title="${esc(p.note||p.username)}"><span class="stats-tab-name">${esc(p.username)}</span><span class="stats-tab-meta" data-live-proxy="${esc(p.username)}" data-live-proxy-field="tabMeta">${esc(p.online||0)} онлайн</span></button>`).join('');
return `<div class="stats-tabs" role="tablist">${tabs}${addTab}</div><section class="stats-proxy-panel ${active.primary?'primary':''} ${active.enabled?'enabled':'disabled'} ${active._pendingMutations?'pending':''}"><div class="stats-proxy-summary selected"><div><div class="stats-proxy-note">${esc(active.note||'Без комментария')}</div></div><div><div class="stats-proxy-label">Всего</div><div class="stats-proxy-num">${esc(clientCount)}</div></div><div><div class="stats-proxy-label">Онлайн</div><div class="stats-proxy-num ${active.online?'good':''}" data-live-proxy="${esc(active.username)}" data-live-proxy-field="online">${esc(active.online||0)}</div></div><div><div class="stats-proxy-label">Заблокировано</div><div class="stats-proxy-num ${blockedClients?'bad':''}">${esc(blockedClients)}</div></div><div><div class="stats-proxy-label">Трафик за сутки</div><div class="stats-proxy-num" data-live-proxy="${esc(active.username)}" data-live-proxy-field="dayTraffic">${esc(active.dayTrafficHuman||'0B')}</div></div><div><div class="stats-proxy-label">Аптайм</div><div class="stats-proxy-num" ${liveAttrs(active.uptimeSeconds,true,'uptime')}>${esc(active.uptime||'—')}</div></div><div class="stats-panel-actions">${accessSwitch}${link?`<button class="icon-action link" data-stat-copy data-copy="${esc(link)}" type="button" title="Скопировать адрес подключения" aria-label="Скопировать адрес подключения">${iconSvg('link')}</button>`:`<button class="icon-action link" type="button" title="Ссылка формируется" aria-label="Ссылка формируется" disabled>${iconSvg('link')}</button>`}<button class="icon-action edit" data-stat-edit="${esc(active.username)}" type="button" title="Редактировать прокси" aria-label="Редактировать прокси">${iconSvg('edit')}</button><button class="icon-action star ${active.primary?'filled':''}" ${active.primary?'disabled':`data-stat-primary="${esc(active.username)}"`} type="button" title="${primaryTitle}" aria-label="${primaryTitle}">${iconSvg('star',active.primary)}</button><button class="icon-action ${active.enabled?'stop':'play'}" data-stat-toggle="${esc(active.username)}" data-enabled="${active.enabled?'1':'0'}" type="button" title="${controlTitle}" aria-label="${controlTitle}">${iconSvg(active.enabled?'stop':'play',true)}</button><button class="icon-action refresh" data-stat-regenerate="${esc(active.username)}" type="button" title="Обновить секрет" aria-label="Обновить секрет">${iconSvg('refresh')}</button><button class="icon-action trash" data-stat-delete="${esc(active.username)}" type="button" title="${deleteTitle}" aria-label="${deleteTitle}" ${proxies.length<=1?'disabled':''}>${iconSvg('trash')}</button></div></div><div class="stats-clients">${statsClientRows(active)}</div></section>`;
}
function reloadUsersView(show=false,force=false){if(state.tab==='users'){if(!force&&renderUsersFromState())return Promise.resolve();return loadUsers(show)}return loadStats(show)}
function bindStatsEvents(){
document.querySelectorAll('[data-stat-proxy-tab]').forEach(b=>b.onclick=e=>{e.stopPropagation();state.activeStatsProxy=b.dataset.statProxyTab;state.clientInfo=null;rememberStatsProxy();renderUsersFromState();loadActiveStatsClientPages(false,true)});
document.querySelectorAll('[data-stat-proxy-add]').forEach(b=>b.onclick=e=>{e.stopPropagation();proxyEditorDialog()});
document.querySelectorAll('[data-stat-copy]').forEach(b=>b.onclick=async e=>{e.stopPropagation();try{await copyText((await post('/api/proxy-link',{proxy:b.dataset.copy})).url,b)}catch(err){notify(err.message,'bad')}});
document.querySelectorAll('[data-stat-edit]').forEach(b=>b.onclick=e=>{e.stopPropagation();const proxy=((state.stats&&state.stats.proxies)||[]).find(item=>item.username===b.dataset.statEdit);if(proxy)proxyEditorDialog(proxy)});
document.querySelectorAll('[data-stat-regenerate]').forEach(b=>b.onclick=e=>{e.stopPropagation();regenerateStatsProxy(b.dataset.statRegenerate)});
document.querySelectorAll('[data-stat-delete]').forEach(b=>b.onclick=e=>{e.stopPropagation();deleteStatsProxy(b.dataset.statDelete)});
document.querySelectorAll('[data-stat-primary]').forEach(b=>b.onclick=e=>{e.stopPropagation();makeStatsProxyPrimary(b.dataset.statPrimary)});
document.querySelectorAll('[data-stat-toggle]').forEach(b=>b.onclick=e=>{e.stopPropagation();toggleStatsProxy(b.dataset.statToggle,b.dataset.enabled!=='1')});
document.querySelectorAll('[data-proxy-access-mode]').forEach(b=>b.onclick=async e=>{e.stopPropagation();const proxy=((state.stats&&state.stats.proxies)||[]).find(item=>item.username===b.dataset.proxy),mode=b.dataset.proxyAccessMode;if(!proxy||proxy._accessPending||proxy.accessMode===mode)return;const previous=proxy.accessMode==='allow'?'allow':'block';proxy.accessMode=mode;proxy._accessPending=true;renderUsersFromState();try{await post('/api/access/proxy/mode',{proxy:proxy.username,mode});notify(mode==='allow'?'Доступ только для разрешённых':'Доступ открыт для всех');delete proxy._accessPending;renderUsersFromState();refreshStatsLive(true)}catch(err){proxy.accessMode=previous;delete proxy._accessPending;renderUsersFromState();notify(err.message,'bad')}});
bindClientGroupToggleEvents();
document.querySelectorAll('[data-client-page]').forEach(b=>b.onclick=async e=>{e.stopPropagation();if(b.disabled)return;try{await loadStatsClientPage(b.dataset.proxy,b.dataset.clientPage,Number(b.dataset.page||1),true)}catch(err){notify('Не удалось загрузить страницу: '+err.message,'bad')}});
document.querySelectorAll('[data-client-favorite]').forEach(b=>b.onclick=async e=>{e.stopPropagation();try{await post('/api/stats/client/favorite',{proxy:b.dataset.proxy,ip:b.dataset.ip,favorite:b.dataset.favorite==='1'});notify('Изменения сохранены');await reloadUsersView(false,true)}catch(err){notify(err.message,'bad')}});
document.querySelectorAll('[data-client-allow]').forEach(b=>b.onclick=async e=>{e.stopPropagation();const adding=b.dataset.allowed==='1';try{await post('/api/access/ip/action',{proxy:b.dataset.proxy,ip:b.dataset.ip,action:adding?'allow':'unallow'});notify(adding?'IP добавлен в разрешённые':'IP удалён из разрешённых');await reloadUsersView(false,true)}catch(err){notify(err.message,'bad')}});
document.querySelectorAll('[data-client-block]').forEach(b=>b.onclick=async e=>{e.stopPropagation();const blocking=b.dataset.blocked==='1';try{await post('/api/access/ip/action',{ip:b.dataset.ip,action:blocking?'block':'unblock'});notify(blocking?'Пользователь заблокирован':'Пользователь разблокирован');await reloadUsersView(false,true)}catch(err){notify(err.message,'bad')}});
document.querySelectorAll('[data-client-map]').forEach(b=>b.onclick=e=>{e.stopPropagation();const menu=b.closest('.client-action-menu');menu?.classList.remove('open');menu?.querySelector('[data-client-menu-toggle]')?.setAttribute('aria-expanded','false');showGeoMap(b.dataset.ip,b.dataset.geo,b.dataset.lat,b.dataset.lon)});
document.querySelectorAll('[data-client-chart]').forEach(b=>b.onclick=e=>{e.stopPropagation();const menu=b.closest('.client-action-menu');menu?.classList.remove('open');menu?.querySelector('[data-client-menu-toggle]')?.setAttribute('aria-expanded','false');showClientChart(b.dataset.proxy,b.dataset.ip)});
document.querySelectorAll('[data-client-traffic-reset]').forEach(b=>b.onclick=async e=>{e.stopPropagation();try{await post('/api/stats/client/traffic/reset',{proxy:b.dataset.proxy,ip:b.dataset.ip});notify('Счётчик трафика сброшен');await reloadUsersView(false,true)}catch(err){notify(err.message,'bad')}});
bindClientGridControls(()=>reloadFilteredStatsClientPages());
}
function uniqueStatsClients(proxies){const map=new Map();(proxies||[]).forEach(p=>(p.clients||[]).forEach(c=>{const prev=map.get(c.ip)||{};map.set(c.ip,{...prev,...c,online:!!(prev.online||c.online),blocked:!!(prev.blocked||c.blocked),favorite:!!(prev.favorite||c.favorite),lastSeen:Math.max(Number(prev.lastSeen||0),Number(c.lastSeen||0)),firstSeen:Math.min(Number(prev.firstSeen||c.firstSeen||0)||Number(c.firstSeen||0),Number(c.firstSeen||prev.firstSeen||0)||Number(prev.firstSeen||0))})}));return [...map.values()]}
function localDayStartSec(offsetDays=0){const d=new Date();d.setHours(0,0,0,0);d.setDate(d.getDate()+offsetDays);return Math.floor(d.getTime()/1000)}
function statsSection(title,cards,cls=''){return `<section class="dashboard-section ${cls}"><h2 class="dashboard-section-title">${esc(title)}</h2><div class="metrics-grid">${cards.join('')}</div></section>`}
function statsLane(title,cards,cls='',extra=''){return `<section class="stats-lane ${cls}"><div class="stats-lane-head"><h2>${esc(title)}</h2></div><div class="stats-lane-grid">${cards.join('')}</div>${extra}</section>`}
function panelNumber(value){const locales={ru:'ru-RU',en:'en-US',de:'de-DE',tr:'tr-TR',pl:'pl-PL'};return new Intl.NumberFormat(locales[currentPanelLanguage]||'ru-RU').format(Math.max(0,Number(value)||0))}
function profileRemainingText(s){if(s.connectProfileRemainingSeconds===null||s.connectProfileRemainingSeconds===undefined)return panelText('Без таймера');const days=Math.max(0,Number(s.connectProfileRemainingDays)||0);if(!days)return panelText('Завершён');if(currentPanelLanguage==='ru')return `${days} ${pluralRu(days,'день','дня','дней')}`;const words={en:['day','days'],de:['Tag','Tage'],tr:['gün','gün'],pl:['dzień','dni']}[currentPanelLanguage]||['day','days'];return `${days} ${days===1?words[0]:words[1]}`}
function marketingPeriodText(s){const days=Math.max(1,Number(s.connectGlobalPeriodDays)||Math.ceil(Math.max(0,Number(s.connectGlobalPeriodSeconds)||0)/86400)||1);if(currentPanelLanguage==='ru')return `${days} ${pluralRu(days,'день','дня','дней')}`;const words={en:['day','days'],de:['Tag','Tage'],tr:['gün','gün'],pl:['dzień','dni']}[currentPanelLanguage]||['day','days'];return `${days} ${days===1?words[0]:words[1]}`}
function statsAdvertisingCell(label,value,key=''){const attr=key?` data-live-stat="${esc(key)}"`:'';return `<div class="stats-advertising-cell"><span>${esc(label)}:</span><strong${attr}>${esc(value)}</strong></div>`}
function statsAdvertisingScope(label,value,key=''){const attr=key?` data-live-stat="${esc(key)}"`:'';return `<div class="stats-advertising-scope"><span>${esc(label)}${value?':':''}</span>${value?`<strong${attr}>${esc(value)}</strong>`:''}</div>`}
function statsAdvertisingHtml(s){return `<section class="stats-advertising"><div class="stats-lane-head"><h2>Реклама</h2></div><div class="stats-advertising-rows"><div class="stats-advertising-row profile">${statsAdvertisingScope('Профиль страницы подключения',s.connectProfileName||'Стандарт','connectProfileName')}${statsAdvertisingCell('Осталось',profileRemainingText(s),'connectProfileRemaining')}${statsAdvertisingCell('Уникальных переходов',panelNumber(s.connectProfileUniqueVisitors),'connectProfileUniqueVisitors')}${statsAdvertisingCell('Всего переходов',panelNumber(s.connectProfileViews),'connectProfileViews')}</div><div class="stats-advertising-row global">${statsAdvertisingScope('Общая статистика показов','')}${statsAdvertisingCell('Период',marketingPeriodText(s),'connectGlobalPeriod')}${statsAdvertisingCell('Уникальных просмотров',panelNumber(s.connectUniqueVisitors),'connectUniqueVisitors')}${statsAdvertisingCell('Сумма просмотров',panelNumber(s.connectTotalViews),'connectTotalViews')}</div></div></section>`}
function contentPendingHtml(){return '<div class="content-pending" aria-busy="true"></div>'}
function renderLoadedContent(container,html){
const search=container.querySelector('[data-client-quick-search]:focus'),cursor=search?.selectionStart;
const reveal=!!container?.querySelector('.content-pending');container.innerHTML=html;
if(search){const next=[...container.querySelectorAll('[data-client-quick-search]')].find(el=>el.dataset.clientGroupCls===search.dataset.clientGroupCls);next?.focus({preventScroll:true});next?.setSelectionRange(cursor,cursor)}
if(reveal&&container.firstElementChild)container.firstElementChild.classList.add('content-reveal')}
function statsLoadingHtml(){return contentPendingHtml()}
function groupStatusChips(proxies){if(!proxies||!proxies.length)return '';return `<div class="group-status-list">${proxies.map(p=>`<span class="group-status-chip ${p.enabled?'enabled':'disabled'}"><i></i><b>${esc(p.username||'—')}</b><em>${p.enabled?'Запущена':'Остановлена'}</em></span>`).join('')}</div>`}
function serverMetricsHtml(){
const ready=!!state.serverMetrics;
const status=state.serverMetricsError?'Нет связи':(ready?'Обновлено':'Сбор данных…');
const updated=state.serverMetrics?.updatedAt?`${panelText('Обновлено')} ${new Date(Number(state.serverMetrics.updatedAt)*1000).toLocaleTimeString()}`:'';
const options=[[1000,'1 секунда'],[30000,'30 секунд'],[60000,'60 секунд']];
return `<section class="server-health-panel" aria-label="${esc(panelText('Состояние сервера'))}"><div class="server-health-toolbar"><div class="server-health-title"><h2>${esc(panelText('Состояние сервера'))}</h2><span id="serverMetricsState" class="server-health-state ${state.serverMetricsError?'error':ready?'ready':'loading'}">${esc(panelText(status))}</span><small id="serverMetricsUpdated">${esc(updated)}</small></div><label class="server-health-interval"><span>${esc(panelText('Интервал обновления'))}</span><select id="serverMetricsInterval" class="input">${options.map(([value,label])=>`<option value="${value}" ${Number(state.serverMetricsInterval)===value?'selected':''}>${esc(panelText(label))}</option>`).join('')}</select></label></div><div class="server-health-grid">${serverHealthCard('cpu','ЦП','cpu')} ${serverHealthCard('memory','Память','memory')} ${serverHealthCard('disk','Диск','disk')} ${serverHealthCard('load','Ср. загрузка','load')} ${serverHealthCard('network','Сеть','network')}</div></section>`;
}
function serverHealthIcon(name){
const paths={cpu:'<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4m6-4v4M9 18v4m6-4v4M2 9h4m-4 6h4m12-6h4m-4 6h4"/>',memory:'<rect x="4" y="6" width="16" height="12" rx="2"/><path d="M8 9v6m4-6v6m4-6v6M2 9h2m-2 6h2m16-6h2m-2 6h2"/>',disk:'<ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',load:'<path d="M3 17h3l3-10 4 14 3-9 2 5h3"/>',network:'<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 8h.01M11 8h.01M15 8h.01M7 12h10M7 16h10"/>'};
return `<svg class="server-health-svg" viewBox="0 0 24 24" aria-hidden="true">${paths[name]||paths.cpu}</svg>`;
}
function serverHealthCard(key,label,icon){
const content=key==='load'?'<div class="server-health-load"><span><b data-server-metric="load1">—</b><small>'+esc(panelText('1 мин'))+'</small></span><span><b data-server-metric="load5">—</b><small>'+esc(panelText('5 мин'))+'</small></span><span><b data-server-metric="load15">—</b><small>'+esc(panelText('15 мин'))+'</small></span></div>':key==='network'?'<div class="server-health-network"><span><b class="down">↓</b><span><small>'+esc(panelText('Входящий'))+'</small><strong data-server-metric="networkRx">—</strong></span></span><span><b class="up">↑</b><span><small>'+esc(panelText('Исходящий'))+'</small><strong data-server-metric="networkTx">—</strong></span></span></div>':`<strong class="server-health-value" data-server-metric="${key}">—</strong><div class="server-health-progress" role="progressbar" aria-label="${esc(panelText(label))}" aria-valuemin="0" aria-valuemax="100"><span data-server-progress="${key}"></span></div><small class="server-health-detail" data-server-detail="${key}">${esc(panelText('Сбор данных…'))}</small>`;
return `<article class="server-health-card ${key}"><div class="server-health-card-head"><span class="server-health-icon">${serverHealthIcon(icon)}</span><span>${esc(panelText(label))}</span></div><div class="server-health-card-content">${content}</div></article>`;
}
function serverMetricsNumber(value,digits=1){if(value===null||value===undefined||!Number.isFinite(Number(value)))return '—';const locales={ru:'ru-RU',en:'en-US',de:'de-DE',tr:'tr-TR',pl:'pl-PL'};return new Intl.NumberFormat(locales[currentPanelLanguage]||'ru-RU',{minimumFractionDigits:digits,maximumFractionDigits:digits}).format(Number(value))}
function serverMetricsRate(value){if(value===null||value===undefined||!Number.isFinite(Number(value)))return '—';const kbps=Math.max(0,Number(value))*8/1000;if(kbps>=1000)return `${serverMetricsNumber(kbps/1000,2)} Mbps`;return `${serverMetricsNumber(kbps,2)} Kbps`}
function updateServerMetricsDom(data=state.serverMetrics){
if(!data)return;
const set=(key,value)=>document.querySelectorAll(`[data-server-metric="${key}"]`).forEach(el=>{el.textContent=value});
const percent=(value)=>value===null||value===undefined?'—':`${serverMetricsNumber(value,1)}%`;
set('cpu',percent(data.cpuPercent));set('memory',percent(data.memoryPercent));set('disk',percent(data.diskPercent));
document.querySelectorAll('[data-server-detail="cpu"]').forEach(el=>{el.textContent=data.sampleSeconds?`${panelText('За интервал')} ${serverMetricsNumber(data.sampleSeconds,1)} ${panelText('сек')}`:panelText('Сбор данных…')});
const memoryTotal=Number(data.memoryTotalBytes||0),memoryUsed=Number(data.memoryUsedBytes||0),diskTotal=Number(data.diskTotalBytes||0),diskUsed=Number(data.diskUsedBytes||0);
document.querySelectorAll('[data-server-detail="memory"]').forEach(el=>{el.textContent=memoryTotal?`${panelText('Использовано')} ${fmtBytesJs(memoryUsed)} / ${fmtBytesJs(memoryTotal)}`:panelText('Нет данных')});
document.querySelectorAll('[data-server-detail="disk"]').forEach(el=>{el.textContent=diskTotal?`${panelText('Использовано')} ${fmtBytesJs(diskUsed)} / ${fmtBytesJs(diskTotal)}`:panelText('Нет данных')});
[['cpu',data.cpuPercent],['memory',data.memoryPercent],['disk',data.diskPercent]].forEach(([key,value])=>document.querySelectorAll(`[data-server-progress="${key}"]`).forEach(el=>{el.style.width=`${Math.max(0,Math.min(100,Number(value)||0))}%`;el.parentElement?.setAttribute('aria-valuenow',String(Math.round(Number(value)||0)))}));
const load=Array.isArray(data.loadAverage)?data.loadAverage:[];set('load1',load.length?serverMetricsNumber(load[0],2):'—');set('load5',load.length?serverMetricsNumber(load[1],2):'—');set('load15',load.length?serverMetricsNumber(load[2],2):'—');
set('networkRx',serverMetricsRate(data.networkRxBytesPerSecond));set('networkTx',serverMetricsRate(data.networkTxBytesPerSecond));
const status=document.getElementById('serverMetricsState');if(status){status.textContent=panelText(state.serverMetricsError?'Нет связи':'Обновлено');status.classList.toggle('error',!!state.serverMetricsError);status.classList.toggle('ready',!state.serverMetricsError)}
const updated=document.getElementById('serverMetricsUpdated');if(updated)updated.textContent=data.updatedAt?`${panelText('Обновлено')} ${new Date(Number(data.updatedAt)*1000).toLocaleTimeString()}`:'';
}
async function refreshServerMetrics(){
if(state.tab!=='stats'||state.serverMetricsBusy)return;
state.serverMetricsBusy=true;
try{state.serverMetrics=await api('/api/server/metrics');state.serverMetricsError='';updateServerMetricsDom()}catch(err){if(err.status===401){authView(false);return}state.serverMetricsError=err.message||'ошибка связи';const status=document.getElementById('serverMetricsState');if(status){status.textContent=panelText('Нет связи');status.classList.remove('ready');status.classList.add('error')}if(state.serverMetrics)updateServerMetricsDom(state.serverMetrics)}finally{state.serverMetricsBusy=false}
}
function stopServerMetricsPolling(){if(state.serverMetricsTimer){clearInterval(state.serverMetricsTimer);state.serverMetricsTimer=null}state.serverMetricsTimerDelay=0}
function syncServerMetricsPolling(){
if(state.tab!=='stats'){stopServerMetricsPolling();return}
const delay=[1000,30000,60000].includes(Number(state.serverMetricsInterval))?Number(state.serverMetricsInterval):30000;
if(state.serverMetricsTimer&&state.serverMetricsTimerDelay===delay)return;
stopServerMetricsPolling();state.serverMetricsTimerDelay=delay;refreshServerMetrics();state.serverMetricsTimer=setInterval(refreshServerMetrics,delay);
}
function bindServerMetricsControls(){
const select=document.getElementById('serverMetricsInterval');if(!select)return;
select.value=String(state.serverMetricsInterval);
select.onchange=()=>{const value=Number(select.value);if(![1000,30000,60000].includes(value))return;state.serverMetricsInterval=value;try{localStorage.setItem(serverMetricsIntervalKey,String(value))}catch(e){}syncServerMetricsPolling()};
}
function statsDashboardHtml(s,access){
const proxies=s.proxies||[];
const clients=uniqueStatsClients(proxies);
const today=localDayStartSec(0),week=localDayStartSec(-6),month=localDayStartSec(-29);
const onlineToday=Number(s.uniqueOnlineToday??clients.filter(c=>c.online||Number(c.lastSeen||0)>=today).length);
const onlineWeek=Number(s.uniqueOnlineWeek??clients.filter(c=>c.online||Number(c.lastSeen||0)>=week).length);
const onlineMonth=Number(s.uniqueOnlineMonth??clients.filter(c=>c.online||Number(c.lastSeen||0)>=month).length);
const favorites=Number(s.favoriteClientIps??clients.filter(c=>c.favorite).length);
const blocked=Number(access?access.blocked:(s.blockedClientIps??clients.filter(c=>c.blocked).length));
const allowed=access?Number(access.allowed||0):0;
const enabled=proxies.filter(p=>p.enabled).length,disabled=proxies.length-enabled;
const onlineGroups=proxies.filter(p=>Number(p.online||0)>0).length;
const dayHint='С начала календарных суток по часовому поясу сервера; это не последние 24 часа.';
const trafficWeekHint='С начала календарной недели по часовому поясу сервера.';
const trafficMonthHint='С начала календарного месяца по часовому поясу сервера.';
const onlineWeekHint='За последние 7 календарных дней по часовому поясу сервера.';
const onlineMonthHint='За последние 30 календарных дней по часовому поясу сервера.';
return serverMetricsHtml()+'<div class="stats-mosaic">'+[
statsLane('Трафик',[
statCard('За сутки',esc(s.trafficDayHuman||'0B'),'good','trafficDay',dayHint),
statCard('За неделю',esc(s.trafficWeekHuman||'0B'),'','trafficWeek',trafficWeekHint),
statCard('За месяц',esc(s.trafficMonthHuman||'0B'),'','trafficMonth',trafficMonthHint),
statCard('Всего',esc(s.trafficTotalHuman||'0B'),'','trafficTotal','С момента начала сбора статистики панелью.')
],'traffic-lane'),
statsLane('Онлайн',[
statCard('Уникальные IP онлайн',esc(s.active||0),'good','active','Количество уникальных IP; один IP на двух прокси считается один раз.'),
statCard('Сегодня',esc(onlineToday),'','',dayHint),
statCard('За неделю',esc(onlineWeek),'warn','',onlineWeekHint),
statCard('За месяц',esc(onlineMonth),'','',onlineMonthHint)
],'online-lane'),
statsLane('Прокси',[
statCard('Всего прокси',esc(proxies.length)),
statCard('Включено',esc(enabled),enabled?'good':''),
statCard('Выключено',esc(disabled),disabled?'bad':''),
statCard('Сейчас с онлайн',esc(onlineGroups),onlineGroups?'good':'')
],'groups-lane'),
statsLane('Пользователи',[
statCard('Всего уникальных IP',esc(s.uniqueClientIps??clients.length)),
statCard('Избранных IP',esc(favorites),'warn'),
statCard('Правил блокировки',esc(blocked),'bad'),
statCard('Разрешено',esc(allowed),'good')
],'users-lane')
].join('')+'</div>'+statsAdvertisingHtml(s);
}


async function loadStats(showLoading){
const c=document.getElementById('content');if(showLoading)c.innerHTML=statsLoadingHtml();
try{
const statsResponse=await api('/api/stats?fresh=1');
state.stats=applyPendingProxyStates(statsResponse);
try{state.access=await api('/api/access')}catch(e){state.access=null}
renderStatsFromState()
}catch(err){if(err.status===401)return authView(false);c.innerHTML='<div class="empty bad">'+esc(err.message)+'</div>'}
}


function renderStatsFromState(){const c=document.getElementById('content');const s=state.stats;if(!c||!s)return false;updateBrand(s.name,s.logoUrl);state.connectUrl=s.connectUrl||'';updateDomainButton();updateTopService(s);renderLoadedContent(c,`<section class="content-panel stats-page-panel">${statsDashboardHtml(s,state.access)}<section class="daily-chart" id="dailyStats"></section></section>`);bindDailyChart(document.getElementById("dailyStats"));tickLiveTimers();bindServerMetricsControls();syncServerMetricsPolling();return true}
async function loadUsers(showLoading){
const c=document.getElementById('content');if(showLoading)c.innerHTML=contentPendingHtml();
try{const s=applyPendingProxyStates(await api('/api/stats'));state.stats=s;
if(!activeStatsProxy())state.activeStatsProxy=(s.proxies?.find(p=>p.primary)||s.proxies?.[0])?.username||''
await loadActiveStatsClientPages(false,false);if(state.tab==='users')renderUsersFromState()}catch(err){if(err.status===401)return authView(false);c.innerHTML=`<div class="empty bad">${esc(err.message)}</div>`}}
function renderUsersFromState(){const c=document.getElementById('content');const s=state.stats;if(!c||!s)return false;updateBrand(s.name,s.logoUrl);state.connectUrl=s.connectUrl||'';updateDomainButton();updateTopService(s);const proxies=s.proxies||[];renderLoadedContent(c,`<section class="content-panel users-panel">${statsProxyList(proxies)}</section>`);bindStatsEvents();tickLiveTimers();scheduleStatsPanelAlign();return true}
function accessStatsMap(){const map=new Map();((state.stats&&state.stats.proxies)||[]).forEach(proxy=>(proxy.clients||[]).forEach(c=>{const key=`${proxy.username}|${c.ip}`;map.set(key,{...c,proxy:proxy.username,proxyName:proxy.username})}));return map}
function accessTableScope(tab=state.accessTab){return {history:'accessHistory',favorites:'accessFavorites',allowed:'accessAllowed',blocked:'accessBlocked'}[tab]||'accessHistory'}
function accessPlainIp(value){const ip=String(value||'').trim();return !!ip&&!ip.includes('/')&&/^[0-9a-f:.]+$/i.test(ip)}
function accessTableItems(items,ruleMode=''){
const stats=accessStatsMap();
const history=new Map(((state.access&&state.access.history)||[]).map(item=>[`${item.proxy||''}|${item.ip}`,item]));
return (items||[]).map(raw=>{
const ip=String(raw.ip||raw.entry||''),proxy=String(raw.proxy||'');
const key=`${proxy}|${ip}`,stat=stats.get(key),seen=history.get(key)||{},hasLiveStats=!!stat,hasLiveHistory=seen.totalSeconds!==undefined;
const merged={...stat,...seen,...raw,ip,proxy};
const current=(field,fallback)=>hasLiveHistory&&seen[field]!==undefined?seen[field]:hasLiveStats?stat[field]:fallback;
const totalSeconds=Number(current('totalSeconds',merged.totalSeconds)||0);
const totalTraffic=Number(current('totalTraffic',merged.totalTraffic)||0);
const dayTraffic=Number(current('dayTraffic',merged.dayTraffic)||0);
return {
...merged,
proxyName:merged.proxyName||proxy||'Все прокси',
geo:merged.geo||'—',
online:seen.online!==undefined?!!seen.online:hasLiveStats?!!stat.online:!!raw.online,
lastSeen:Number(current('lastSeen',merged.lastSeen)||0),
activeSince:Number(current('activeSince',merged.activeSince)||0),
favorite:!!(stat?.favorite||seen.favorite||raw.favorite),
blocked:ruleMode==='block'||!!(seen.blocked||raw.blocked),
allowed:ruleMode==='allow'||!!(seen.allowed||raw.allowed),
dayTraffic,
totalTraffic,
totalSeconds,
dayTrafficHuman:current('dayTrafficHuman',merged.dayTrafficHuman)||fmtBytesJs(dayTraffic),
totalTrafficHuman:current('totalTrafficHuman',merged.totalTrafficHuman)||fmtBytesJs(totalTraffic),
totalTime:current('totalTime',merged.totalTime)||'0м',
_ruleMode:ruleMode,
_note:String(raw.note||'')
}
})
}
function accessHistoryRow(item){
const plainIp=accessPlainIp(item.ip),online=!!item.online,blocked=!!item.blocked,allowed=!!item.allowed,favorite=!!item.favorite;
const clientKey=`${item.proxy||''}|${item.ip}`;
const status=clientStatus(item),geo=geoParts(item),lat=Number(item.lat),lon=Number(item.lon),hasMap=plainIp&&Number.isFinite(lat)&&Number.isFinite(lon);
const mapItem=hasMap?`<button class="client-menu-item" data-client-map data-ip="${esc(item.ip)}" data-geo="${esc(item.geo||'—')}" data-lat="${esc(lat)}" data-lon="${esc(lon)}" type="button" role="menuitem">${iconSvg('map-pin')}<span>Показать на карте</span></button>`:`<button class="client-menu-item" disabled type="button" role="menuitem">${iconSvg('map-pin')}<span>Координаты пока не получены</span></button>`;
const chartItem=plainIp&&item.proxy?`<button class="client-menu-item" data-client-chart data-proxy="${esc(item.proxy)}" data-ip="${esc(item.ip)}" type="button" role="menuitem">${iconSvg('chart')}<span>График пользователя</span></button>`:`<button class="client-menu-item" disabled type="button" role="menuitem">${iconSvg('chart')}<span>Статистика пока не получена</span></button>`;
const moreControl=`<div class="client-dropdown client-action-menu"><button class="icon-action more" data-client-menu-toggle type="button" title="Дополнительные действия" aria-label="Дополнительные действия" aria-haspopup="menu" aria-expanded="false">${iconSvg('more')}</button><div class="client-menu client-action-menu-items" role="menu">${mapItem}${chartItem}</div></div>`;
const favoriteControl=plainIp&&item.proxy?`<button class="icon-action star ${favorite?'filled':''}" data-access-ip-action="${favorite?'unfavorite':'favorite'}" data-proxy="${esc(item.proxy)}" data-ip="${esc(item.ip)}" type="button" title="${favorite?'Убрать из избранного':'Добавить в избранное'}" aria-label="${favorite?'Убрать из избранного':'Добавить в избранное'}">${iconSvg('star',favorite)}</button>`:`<button class="icon-action star" disabled type="button" title="Действие недоступно" aria-label="Действие недоступно">${iconSvg('star')}</button>`;
const allowControl=item._ruleMode==='allow'?`<button class="icon-action allow active" data-remove="${esc(item.ip)}" data-remove-mode="allow" data-proxy="${esc(item.proxy)}" type="button" title="Убрать из разрешённых" aria-label="Убрать из разрешённых">${iconSvg('check')}</button>`:`<button class="icon-action allow ${allowed?'active':''}" ${plainIp&&item.proxy?`data-access-ip-action="${allowed?'unallow':'allow'}" data-proxy="${esc(item.proxy)}" data-ip="${esc(item.ip)}"`:'disabled'} type="button" title="${allowed?'Убрать из разрешённых':'Добавить в разрешённые'}" aria-label="${allowed?'Убрать из разрешённых':'Добавить в разрешённые'}">${iconSvg('check')}</button>`;
const blockControl=item._ruleMode==='block'?`<button class="icon-action unblock active" data-remove="${esc(item.ip)}" data-remove-mode="block" type="button" title="Разблокировать" aria-label="Разблокировать">${iconSvg('unlock')}</button>`:`<button class="icon-action ${blocked?'unblock active':'block'}" ${plainIp?`data-access-ip-action="${blocked?'unblock':'block'}" data-ip="${esc(item.ip)}"`:'disabled'} type="button" title="${blocked?'Разблокировать':'Заблокировать'}" aria-label="${blocked?'Разблокировать':'Заблокировать'}">${iconSvg(blocked?'unlock':'ban')}</button>`;
const cells={activeSince:`<div class="client-cell client-status-text ${online?'online':''}" data-mobile-label="Статус" data-live-client="${esc(clientKey)}" data-live-client-field="seen" data-live-seen="${esc(Number(item.lastSeen||0))}" data-live-seen-online="${online?'1':'0'}">${esc(relativeSeen(item.lastSeen,online))}</div>`,provider:`<div class="client-cell provider-value" data-mobile-label="Провайдер" title="${esc(item.provider||'—')}" tabindex="0" aria-label="Провайдер: ${esc(item.provider||'неизвестен')}"><span>${esc(item.provider||'—')}</span></div>`,ip:`<div class="access-ip-cell" data-mobile-label="IP-адрес"><strong>${esc(item.ip)}</strong>${item._note?`<span title="${esc(item._note)}">${esc(item._note)}</span>`:''}</div>`,proxy:`<div class="client-cell access-proxy-cell" data-mobile-label="Прокси" title="${esc(item.proxyName||item.proxy||'Все прокси')}">${esc(item.proxyName||item.proxy||'Все прокси')}</div>`,country:`<div class="client-cell" data-mobile-label="Страна">${esc(geo.country)}</div>`,region:`<div class="client-cell" data-mobile-label="Регион">${esc(geo.region)}</div>`,city:`<div class="client-cell" data-mobile-label="Город">${esc(geo.city)}</div>`,dayTraffic:`<div class="stats-proxy-num" data-mobile-label="Трафик за сутки" data-live-client="${esc(clientKey)}" data-live-client-field="dayTraffic">${esc(item.dayTrafficHuman||'0B')}</div>`,totalTraffic:`<div class="stats-proxy-num" data-mobile-label="Сумма трафика" data-live-client="${esc(clientKey)}" data-live-client-field="totalTraffic">${esc(item.totalTrafficHuman||'0B')}</div>`,totalSeconds:`<div class="stats-proxy-num" data-mobile-label="Сумма времени" title="Накопленное время по сессиям; текущая сессия обновляется в реальном времени." data-live-client="${esc(clientKey)}" data-live-client-field="totalSeconds" ${liveAttrs(item.totalSeconds,online,'duration')}>${esc(fmtDurationLiveJs(item.totalSeconds))}</div>`,actions:`<div class="client-actions">${favoriteControl}${allowControl}${blockControl}${moreControl}</div>`};
return `<article class="client-row access-client-row ${status} ${allowed?'allowed':''} ${favorite?'favorite':''}" data-access-client-row="${esc(clientKey)}" data-client-row="${esc(clientKey)}">${(state.accessClientColumnOrder||accessClientColumnKeys).map(key=>cells[key]||'').join('')}</article>`;
}
function botCleanupControls(a){
const enabled=!!a.botCleanupEnabled,minutes=Math.max(1,Math.min(10,Number(a.botCleanupMinutes||5)));
const candidates=Math.max(0,Number(a.botCleanupCandidateCount||0));
const options=Array.from({length:10},(_,index)=>{const value=index+1;return '<option value="'+value+'" '+(value===minutes?'selected':'')+'>'+value+' мин.</option>'}).join('');
const recordWord=candidates%10===1&&candidates%100!==11?'запись':candidates%10>=2&&candidates%10<=4&&(candidates%100<12||candidates%100>14)?'записи':'записей';
const note='Нулевой трафик: '+candidates+' '+recordWord+'. Удалим их и дневную историю, если трафик не появится за выбранный срок.';
return '<div class="bot-cleanup-controls"><label class="bot-cleanup-toggle" title="'+note+'"><input id="botCleanupEnabled" type="checkbox" '+(enabled?'checked':'')+'><span>Удалять записи без трафика</span></label><label class="bot-cleanup-period '+(enabled?'':'disabled')+'"><span>Период ожидания</span><select id="botCleanupMinutes" '+(enabled?'':'disabled')+'>'+options+'</select></label><span class="bot-cleanup-note" role="note" title="'+note+'">'+note+'</span></div>';
}


function accessPanelCaption(subtitle,count){return `<div class="access-panel-caption"><span>${esc(subtitle)}</span><span class="counter">${esc(count)}</span></div>`}
function accessProxyFilterHead(scope,index){return clientTextFilterHead('proxy','Прокси',index,scope,'access')}
function accessSortControls(scope){return `${clientFilterToolbar(scope)}<div class="client-sortbar access-client-sortbar">${(state.accessClientColumnOrder||accessClientColumnKeys).map((key,index)=>key==='proxy'?accessProxyFilterHead(scope,index):clientColumnHead(key,index,scope,'access')).join('')}</div>`}
function accessTableMarkup(items,scope,emptyText){const visible=['accessAllowed','accessBlocked'].includes(scope)?sortedClients(filteredClients(items,scope),scope):items;const rows=visible.length?visible.map(accessHistoryRow).join(''):`<div class="client-empty">${esc(items.length?'Нет строк с выбранными фильтрами':emptyText)}</div>`;return `<div class="access-client-table"><div class="client-groups access-client-groups" style="${esc(accessClientGridStyle())}"><section class="client-group"><div class="client-group-inner">${accessSortControls(scope)}${rows}${groupPagination(cls)}</div></section></div></div>`}
function accessHistoryGroup(title,items,cls,scope,emptyText,total=items.length,online=items.filter(item=>item.online).length){const proxy={username:'access-history'};const key=clientGroupKey(proxy,cls);const collapsed=isClientGroupCollapsed(proxy,cls);const visible=['accessAllowed','accessBlocked'].includes(scope)?sortedClients(filteredClients(items,scope),scope):items;const rows=visible.length?visible.map(accessHistoryRow).join(''):`<div class="client-empty">${esc(items.length?'Нет пользователей с выбранными фильтрами':emptyText)}</div>`;return `<section class="client-group ${cls} ${collapsed?'collapsed':''}" data-client-group="${esc(key)}"><button class="client-group-title ${cls}" data-client-group-toggle="${esc(key)}" type="button" aria-expanded="${collapsed?'false':'true'}"><span class="client-group-indicator"></span><span>${esc(title)}</span><span class="client-group-meta" data-live-access-group="${esc(cls)}">Всего: ${esc(total)} · Онлайн: ${esc(online)}</span></button><div class="client-group-wrap ${collapsed?'':'open'}"><div class="client-group-inner">${accessSortControls(scope)}${rows}${groupPagination(cls)}</div></div></section>`}
function accessGroupedHistoryPanel(items,a){
const enriched=accessTableItems(items);
const favorites=enriched.filter(item=>item.favorite);
const regular=enriched.filter(item=>!item.favorite);
const favoriteTotal=Number(a.favoriteHistoryTotal??favorites.length);
const regularTotal=Math.max(0,Number(a.historyTotal??enriched.length)-favoriteTotal);
const favoriteOnline=Number(a.favoriteOnline??(state.stats?.proxies||[]).reduce((sum,proxy)=>sum+Number(proxy.favoriteOnlineCount||0),0));
const regularOnline=Number(a.regularOnline??(state.stats?.proxies||[]).reduce((sum,proxy)=>sum+Number(proxy.regularOnlineCount||0),0));
const meta=a.historyGroups||{};
const favoriteGroup=favoriteTotal?accessHistoryGroup('Избранные',favorites,'favorite','accessHistoryFavorite','Нет совпадений по заданным фильтрам',meta.favorite?.total??favoriteTotal,meta.favorite?.online??favoriteOnline):'';
const regularGroup=accessHistoryGroup('Пользователи',regular,'regular','accessHistoryRegular',regularTotal?'Нет совпадений по заданным фильтрам':'Подключений пока нет',meta.regular?.total??regularTotal,meta.regular?.online??regularOnline);
return '<div class="access-panel-caption history-tools" role="group" aria-label="Настройки очистки истории. История хранит отдельную запись для каждой пары прокси и IP.">'+botCleanupControls(a)+'</div><div class="access-client-table"><div class="client-groups access-client-groups access-history-groups" style="'+esc(accessClientGridStyle())+'">'+favoriteGroup+regularGroup+'</div></div>';
}


function groupPagination(cls){
 const m=state.access?.historyGroups?.[cls]
 return m?accessHistoryPagination({historyPage:m.page,historyPages:m.pages,historyVisibleTotal:m.total},cls==='favorite'?'pinned':'history'):''
}
function accessHistoryPagination(a=state.access,group='favorites'){if(!a)return '';const total=Number(a.historyVisibleTotal??a.historyTotal??0),page=Number(a.historyPage||1),pages=Number(a.historyPages||1);if(pages<=1)return '';return '<nav class="client-pagination access-history-pagination" aria-label="Страницы истории"><span>Показаны '+((page-1)*100+1)+'–'+Math.min(page*100,total)+' из '+total+'</span><div><button class="btn" data-access-history-page="'+group+'" data-page="'+(page-1)+'" type="button" '+(page<=1?'disabled':'')+'>Назад</button><span>Страница '+page+' из '+pages+'</span><button class="btn" data-access-history-page="'+group+'" data-page="'+(page+1)+'" type="button" '+(page>=pages?'disabled':'')+'>Вперёд</button></div></nav>'}
function accessHistoryPanel(items,title,subtitle,emptyText,total=null){const enriched=accessTableItems(items),count=Number(total??enriched.length);return accessPanelCaption(subtitle,count)+accessTableMarkup(enriched,accessTableScope(),emptyText)+accessHistoryPagination()}
function accessRulesPanel(mode,entries){const blocked=mode==='block',proxies=(state.stats&&state.stats.proxies)||[],selected=proxies.find(proxy=>proxy.username===state.activeStatsProxy)||proxies.find(proxy=>proxy.primary)||proxies[0],proxyField=blocked?'':`<label class="field"><span class="field-label">Прокси</span><select class="input" name="proxy" required>${proxies.map(proxy=>`<option value="${esc(proxy.username)}" ${proxy===selected?'selected':''}>${esc(proxy.username)}</option>`).join('')}</select></label>`;const subtitle=blocked?'Эти IP и сети не могут подключаться ни к одному прокси':'Разрешение действует только для выбранного прокси';const enriched=accessTableItems(entries,mode);return `${accessPanelCaption(subtitle,enriched.length)}<form class="access-list-toolbar ${blocked?'':'with-proxy'}" id="accessListForm" data-access-list-mode="${mode}">${proxyField}<label class="field"><span class="field-label">IP или CIDR</span><input class="input" name="entry" placeholder="192.0.2.1 или 192.0.2.0/24" required></label><label class="field"><span class="field-label">Комментарий</span><input class="input" name="note" placeholder="Необязательно"></label><button class="btn primary" type="submit">Добавить</button></form>${accessTableMarkup(enriched,accessTableScope(),blocked?'Заблокированных адресов пока нет':'Разрешённых адресов пока нет')}${entries.length?`<div class="access-rule-footer"><button class="btn danger" data-clear-access-list="${mode}" type="button">${blocked?'Очистить список':'Очистить для выбранного прокси'}</button></div>`:''}`}
function renderAccessFromState(){
const c=document.getElementById('content'),a=state.access;if(!c||!a)return false;
updateTopService(state.stats||state.settings);
const history=a.history||[],favorites=history.filter(x=>x.favorite);
const favoriteTotal=Number(a.favoriteHistoryTotal??favorites.length),historyTotal=Number(a.historyTotal??history.length);
const blockedEntries=a.blockedEntries||[],allowedEntries=a.allowedEntries||[];
const tabs=[['history','История подключений',historyTotal],['favorites','Избранные',favoriteTotal],['allowed','Разрешённые',allowedEntries.length],['blocked','Заблокированные',blockedEntries.length]];
if(!tabs.some(([key])=>key===state.accessTab))state.accessTab='history';
const tabHtml=tabs.map(([key,label,count])=>'<button class="access-tab '+key+' '+(state.accessTab===key?'active':'')+'" data-access-tab="'+key+'" type="button" role="tab" aria-selected="'+(state.accessTab===key?'true':'false')+'"><span class="access-tab-title">'+label+'</span><span class="access-tab-meta">'+((key==='history'||key==='favorites')?'Записей: ':'Правил: ')+count+'</span></button>').join('');
let panel='';
if(state.accessTab==='favorites')panel=accessHistoryPanel(favorites,'Избранные','Закреплённые записи по парам «прокси — IP»',favoriteTotal?'Нет совпадений по заданным фильтрам':'Избранных записей пока нет',a.historyVisibleTotal);
else if(state.accessTab==='allowed')panel=accessRulesPanel('allow',allowedEntries);
else if(state.accessTab==='blocked')panel=accessRulesPanel('block',blockedEntries);
else panel=accessGroupedHistoryPanel(history,a);
const onlineHint='Количество активных пар «прокси — IP»; один IP на двух прокси учитывается дважды.';
renderLoadedContent(c,'<section class="content-panel access-panel"><div class="metrics-grid access-metrics">'+statCard('Активные пары «прокси — IP»',esc(a.online),'good','accessOnline',onlineHint)+statCard('Избранных записей',esc(favoriteTotal),'warn')+statCard('Разрешено',esc(a.allowed),'good')+statCard('Заблокировано',esc(a.blocked),'bad')+'</div><div class="access-tabs" role="tablist">'+tabHtml+'</div><section class="access-tab-panel '+state.accessTab+'" role="tabpanel">'+panel+'</section></section>');
bindAccessEvents();scheduleAccessPanelAlign();return true;
}


function bindAccessEvents(){
document.querySelectorAll('[data-access-tab]').forEach(b=>b.onclick=()=>{if(state.accessTab===b.dataset.accessTab)return;state.accessTab=b.dataset.accessTab;rememberAccessTab();renderAccessFromState();loadAccess(false)});
document.querySelectorAll('[data-access-history-page]').forEach(b=>b.onclick=()=>{const group=b.dataset.accessHistoryPage,page=Math.max(1,Number(b.dataset.page||1));state.accessPages[group]=page;loadAccess(false)});
const cleanupToggle=document.getElementById('botCleanupEnabled'),cleanupMinutes=document.getElementById('botCleanupMinutes');const saveBotCleanup=async()=>{if(!cleanupToggle||!cleanupMinutes)return;const enabled=cleanupToggle.checked,minutes=Number(cleanupMinutes.value||5);if(enabled&&!state.access?.botCleanupEnabled){cleanupToggle.disabled=true;cleanupMinutes.disabled=true;const candidates=Math.max(0,Number(state.access?.botCleanupCandidateCount||0));const confirmed=await richConfirmDialog('Включить очистку записей без трафика?',candidates+' записей сейчас имеют нулевой трафик. Если они не получат трафик за '+minutes+' мин., панель удалит их из истории подключений вместе с дневной историей трафика. Удаление необратимо без резервной копии.','Включить очистку',true);if(!confirmed){cleanupToggle.checked=false;cleanupToggle.disabled=false;cleanupMinutes.disabled=!state.access?.botCleanupEnabled;return}}cleanupToggle.disabled=true;cleanupMinutes.disabled=true;try{const result=await post('/api/access/bot-cleanup',{enabled,minutes});const saved=result.botCleanup||{enabled,minutes};state.access.botCleanupEnabled=!!saved.enabled;state.access.botCleanupMinutes=Number(saved.minutes||minutes);notify(saved.enabled?'Очистка записей без трафика включена: '+saved.minutes+' мин.':'Очистка записей без трафика выключена');renderAccessFromState()}catch(err){notify(err.message,'bad');await loadAccess(false)}};if(cleanupToggle)cleanupToggle.onchange=saveBotCleanup;if(cleanupMinutes)cleanupMinutes.onchange=saveBotCleanup;


const form=document.getElementById('accessListForm');if(form)form.onsubmit=async e=>{e.preventDefault();const fd=new FormData(form),mode=form.dataset.accessListMode,entry=String(fd.get('entry')||'').trim(),proxy=String(fd.get('proxy')||'');try{const query=new URLSearchParams({entry,mode,proxy});const preview=await api('/api/access/conflicts?'+query.toString()),conflicts=preview.conflicts||[];if(conflicts.length){const descriptions=conflicts.map(item=>item.proxy?`${item.entry} — ${item.proxy}`:item.entry).join(', ');const exactConflict=conflicts.some(item=>item.exact);const message=mode==='block'?`Глобальная блокировка запретит адрес для всех прокси. Точное совпадающее разрешение будет удалено; пересекающиеся подсети останутся в списке, но не смогут отменить глобальную блокировку. Найдено: ${descriptions}. Продолжить?`:exactConflict?`Точная глобальная блокировка будет удалена. После этого адрес станет доступен и на других прокси, где открыт общий доступ. Найдено: ${descriptions}. Продолжить?`:`Существующая глобальная блокировка пересекает этот адрес и останется активной, поэтому новое разрешение для прокси «${proxy}» может не сработать. Сначала измените блокирующую подсеть или удалите её. Найдено: ${descriptions}. Продолжить всё равно?`;if(!await richConfirmDialog('Правило пересекается с существующими',message,'Продолжить',true))return}await post('/api/access/add',{entry,note:fd.get('note'),proxy,mode});notify('Адрес добавлен');await loadAccess(false)}catch(err){notify(err.message,'bad')}};
document.querySelectorAll('[data-remove]').forEach(b=>b.onclick=async()=>{b.disabled=true;try{await post('/api/access/remove',{entry:b.dataset.remove,mode:b.dataset.removeMode,proxy:b.dataset.proxy});notify('Правило удалено');await loadAccess(false)}catch(err){b.disabled=false;notify(err.message,'bad')}});
document.querySelectorAll('[data-clear-access-list]').forEach(b=>b.onclick=async()=>{const mode=b.dataset.clearAccessList,proxy=mode==='allow'?form?.elements?.proxy?.value:'',entries=mode==='allow'?(state.access?.allowedEntries||[]).filter(item=>item.proxy===proxy):(state.access?.blockedEntries||[]),scope=mode==='allow'?`для прокси «${proxy}»`:'для всех прокси',confirmed=await richConfirmDialog('Очистить правила доступа?',`Будут удалены ${entries.length} записей ${scope}. Это изменит доступ клиентов сразу после применения.`,'Очистить',true);if(!confirmed)return;try{await post('/api/access/clear',{mode,proxy});notify('Список очищен');await loadAccess(false)}catch(err){notify(err.message,'bad')}});
document.querySelectorAll('[data-access-ip-action]').forEach(b=>b.onclick=async()=>{const action=b.dataset.accessIpAction;const messages={block:'IP заблокирован',unblock:'IP разблокирован',allow:'IP добавлен в разрешённые',unallow:'IP удалён из разрешённых',favorite:'IP добавлен в избранное',unfavorite:'IP удалён из избранного'};b.disabled=true;try{await post('/api/access/ip/action',{proxy:b.dataset.proxy,ip:b.dataset.ip,action});notify(messages[action]||'Изменения сохранены');await loadAccess(false)}catch(err){b.disabled=false;notify(err.message,'bad')}});
document.querySelectorAll('[data-client-map]').forEach(b=>b.onclick=e=>{e.stopPropagation();const menu=b.closest('.client-action-menu');menu?.classList.remove('open');menu?.querySelector('[data-client-menu-toggle]')?.setAttribute('aria-expanded','false');showGeoMap(b.dataset.ip,b.dataset.geo,b.dataset.lat,b.dataset.lon)});
document.querySelectorAll('[data-client-chart]').forEach(b=>b.onclick=e=>{e.stopPropagation();const menu=b.closest('.client-action-menu');menu?.classList.remove('open');menu?.querySelector('[data-client-menu-toggle]')?.setAttribute('aria-expanded','false');showClientChart(b.dataset.proxy,b.dataset.ip)});
bindClientGroupToggleEvents();
bindClientGridControls(()=>{if(!['favorites','history'].includes(state.accessTab))return renderAccessFromState();state.accessPages={history:1,pinned:1,favorites:1};return loadAccess(false)});
}
function historyParams(scope){
 const g=clientGroupControl(scope)
 return {q:g.quickSearch,status:g.statusFilter,sort:g.sortMode,dir:g.sortDir,fields:g.filters}
}
function reportPresets(scope){
 try{return new Map(JSON.parse(localStorage.getItem('historyPresets.'+scope)||'[]'))}catch{return new Map()}
}
function historyTools(scope){
 if(['accessAllowed','accessBlocked'].includes(scope))return ''
 const options=[...reportPresets(scope).keys()].map(name=>`<option>${esc(name)}</option>`).join('')
 const proxy=scope==='regular'?activeStatsProxy():null
 const unassigned=proxy?`<span title="Байты, которые Telemt учёл, но панель не смогла сопоставить с IP во время опроса. Исторически восстановить это соответствие нельзя.">Не распределено всего: <b data-live-proxy="${esc(proxy.username)}" data-live-proxy-field="unassignedTraffic">${esc(proxy.unassignedTrafficHuman||'0B')}</b></span>`:''
 return `<div class="report-tools" data-report="${esc(scope)}"><select aria-label="Наборы фильтров"><option value="">Наборы фильтров</option>${options}</select>
 <button type="button" class="btn" data-save>Сохранить набор</button><button type="button" class="btn" data-remove-set disabled>Удалить набор</button>
 <button type="button" class="btn" data-export>Скачать CSV</button><span>Трафик по IP указан оценочно</span>${unassigned}</div>`
}
function bindHistoryTools(reload){
 document.querySelectorAll('[data-report]').forEach(host=>{
   const scope=host.dataset.report, presets=reportPresets(scope), select=host.querySelector('select')
   const save=()=>localStorage.setItem('historyPresets.'+scope,JSON.stringify([...presets]))
   const selected=()=>{host.querySelector('[data-remove-set]').disabled=!select.value}
   for(const [name,value] of presets)if(JSON.stringify(value)===JSON.stringify(clientGroupControl(scope)))select.value=name
   selected()
   select.onchange=()=>{
     if(select.value){
       state.clientGroupControls[scope]=normalizeClientGroupControl(presets.get(select.value))
       rememberClientGroupControls()
       reload()
     }
     selected()
   }
   host.querySelector('[data-save]').onclick=()=>{
     const name=prompt('Название набора фильтров')?.trim()
     if(!name)return
     if(!presets.has(name))select.add(new Option(name,name))
     presets.set(name,normalizeClientGroupControl(clientGroupControl(scope)))
     save()
     select.value=name
     selected()
   }
   host.querySelector('[data-remove-set]').onclick=()=>{
     if(!select.value)return
     presets.delete(select.value)
     select.remove(select.selectedIndex)
     save()
     select.value=''
     selected()
   }
   host.querySelector('[data-export]').onclick=async()=>{
     const users=scope==='regular'||scope==='favorite', proxy=users?state.activeStatsProxy:''
     const group=users?scope:scope==='accessHistoryRegular'?'regular':'favorite'
     const page=users?state.clientPages[proxy]?.[group]:state.access?.historyGroups?.[group]
     const count=page?.total??state.access?.historyVisibleTotal??0
     const snapshotId=page?.snapshotId??state.access?.snapshotId
     const data={...historyParams(scope),proxy,group,snapshotId}
     if(!count)return notify('Нет совпадений по заданным фильтрам')
     if(!await richConfirmDialog('Скачать CSV?',`Строк в выгрузке: ${count}. Файл содержит IP-адреса и оценочный трафик за всё время.`,'Скачать'))return
     try{
       const file=await api('/api/history/export',{method:'POST',body:JSON.stringify(data)})
       const a=document.createElement('a')
       a.href=URL.createObjectURL(file)
       a.download='history.csv'
       a.click()
       setTimeout(()=>URL.revokeObjectURL(a.href),30000)
     }catch(e){if(e.status===409&&confirm('Данные изменились. Обновить результаты?'))reload();else notify(e.message,'bad')}
   }
 })
}
function accessApiPath(){
 const favorite=state.accessTab==='favorites', grouped=state.accessTab==='history'
 const params=new URLSearchParams({group:favorite?'favorite':grouped?'regular':'all'})
 function add(scope,page,prefix=''){
   const {fields,...rest}=historyParams(scope)
   params.set(prefix+'page',String(state.accessPages[page]||1))
   Object.entries(rest).forEach(([key,value])=>params.set(prefix+key,value))
   Object.entries(fields).forEach(([key,value])=>params.set(prefix+'filter_'+key,value))
 }
 if(favorite)add('accessFavorites','favorites')
 if(grouped){add('accessHistoryRegular','history');add('accessHistoryFavorite','pinned','fav_')}
 return '/api/access?'+params
}
let accessRequest=0
async function loadAccess(showLoading=true){
 const c=document.getElementById('content'),id=++accessRequest,path=accessApiPath()
 if(showLoading)c.innerHTML=contentPendingHtml()
 try{
   const [stats,a]=await Promise.all([api('/api/stats/live'),api(path)])
   if(id!==accessRequest||state.tab!=='access'||path!==accessApiPath())return
   if(a.snapshotId&&stats.snapshotId&&a.snapshotId!==stats.snapshotId)return notify('Данные изменились. Обновите результаты.','bad')
   state.stats=applyPendingProxyStates(stats)
   state.access=a
   const key=state.accessTab==='favorites'?'favorites':'history'
   state.accessPages[key]=Number(a.historyPage||1)
   if(a.historyGroups?.favorite)state.accessPages.pinned=a.historyGroups.favorite.page
   renderAccessFromState()
 }catch(err){
   if(id!==accessRequest||state.tab!=='access')return
   if(err.status===401)return authView(false)
   c.innerHTML=`<div class="empty bad">${esc(err.message)}</div><button type="button" class="btn">Обновить</button>`
   c.querySelector('button').onclick=()=>loadAccess()
 }
}
