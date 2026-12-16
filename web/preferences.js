// Optional features share the settings screen, using the existing panel controls.
async function showAlerts(section, test=false) {
 const text=section.querySelector('[data-alert-info]'), button=section.querySelector('button');
 button.disabled=true;
 try {
  const data=test?await post('/api/notifications/test'):await api('/api/notifications');
  const summary=data.enabled?'Telegram подключён':'Доставка в Telegram выключена';
  text.textContent=[summary,data.error|| (test?'Запрос на проверку принят':''),
   ...(data.alerts?.length?data.alerts:['Активных предупреждений нет'])].filter(Boolean).join(' · ');
  button.hidden=!data.enabled;
 } catch(e) {text.textContent=e.message}
 finally {button.disabled=false}
}

function initPreferences(container,settings) {
 const target=container.querySelector('.settings')||container;
 const panel=document.createElement('section');
 panel.className='content-panel';
 panel.innerHTML=`<div class="panel-header"><h2>Ограничения ключей</h2>
  <select class="input" aria-label="Ключ прокси"></select></div>
  <div class="settings-separator"></div><form class="form"></form>`;
 const select=panel.querySelector('select');
 for (const user of settings.users||[])select.add(new Option(user.username,user.username));
 select.onchange=()=>showLimits(panel,select.value);
 if(select.length){target.append(panel);select.onchange()}
 const alerts=document.createElement('section');
 alerts.className='content-panel';
 alerts.innerHTML=`<div class="panel-header"><h2>Уведомления</h2><button class="btn" type="button" hidden>Проверить доставку</button></div>
 <p data-alert-info role="status" class="muted"></p>`;
 alerts.querySelector('button').onclick=()=>showAlerts(alerts,true);
 target.append(alerts);
 showAlerts(alerts);
}

async function showLimits(panel,username) {
 const form=panel.querySelector('form'), select=panel.querySelector('select');
 const fields={
  expiration_rfc3339:'Действует до (местное время)',
  data_quota_bytes:'Трафик, байт', max_unique_ips:'Число IP',
  max_tcp_conns:'Соединения',rate_limit_up_bps:'Отправка, бит/с',rate_limit_down_bps:'Получение, бит/с'
 };
 const messages={unknown:'Нет данных о квоте',unlimited:'Без квоты',exhausted:'Квота исчерпана',
  pending:'Ожидание начала периода',overdue:'Задержка сброса',schedule_error:'Ошибка расписания',available:'Квота доступна'};
 form.textContent='Проверяем возможности Telemt…';
 form.onsubmit=null;
 try {
   const policy=await api('/api/limits?username='+encodeURIComponent(username));
   if(select.value!==username)return;
   const supported=policy.supported||[], values=policy.values||{}, quota=policy.quota||{};
   const options=Object.keys(fields).filter(key=>supported.includes(key)||key in values);
   if(!options.length){form.textContent='Эта сборка Telemt не подтвердила поддержку ограничений.';return}
   const blocked=options.some(k=>!supported.includes(k));
   const dateValue=value=>{
     if(!value)return '';
     const d=new Date(value);
     return new Date(d-d.getTimezoneOffset()*60000).toISOString().slice(0,19);
   };
   const rows=options.map(key=>{
     const date=key==='expiration_rfc3339', value=date?dateValue(values[key]):values[key]??'';
     return `<label class="field"><span class="field-label">${fields[key]}</span>
       <input class="input" name="${key}" value="${esc(String(value))}" type="${date?'datetime-local':'number'}" step="1" ${date?'':'min="1"'}></label>`;
   });
   const info=[messages[quota.state],quota.remaining_bytes!=null?'Осталось '+Number(quota.remaining_bytes).toLocaleString()+' Б':'',
    quota.nextReset?'Сброс '+new Date(quota.nextReset*1000).toLocaleString():''].filter(Boolean).join(' · ');
   form.innerHTML=`<div class="settings-form-grid">${rows.join('')}</div>
    <div class="muted">${esc(info)}</div><div class="panel-actions"><span role="status">${blocked?'Поддержка прежних ограничений не подтверждена':'Пустое поле снимает ограничение'}</span>
    <button class="btn primary" ${blocked?'disabled':''}>Сохранить</button></div>`;
   form.onsubmit=async e=>{
     e.preventDefault();
     if(blocked)return;
     const button=form.querySelector('button'), status=form.querySelector('[role=status]');
     const values=Object.fromEntries(new FormData(form));
     if(values.expiration_rfc3339)values.expiration_rfc3339=new Date(values.expiration_rfc3339).toISOString();
     select.disabled=button.disabled=true;
     try {
       await post('/api/limits',{key_id:policy.key_id,values});
       await showLimits(panel,username);
       notify('Ограничения применены');
     } catch(e){status.textContent=e.message}
     finally{select.disabled=button.disabled=false}
   };
 }catch(e){if(select.value===username)form.textContent=e.message}
}
