const $ = (id) => document.getElementById(id);
let currentSettings = null;
let selectedChartSymbol = null;
let socket = null;
let toastTimer = null;

function escapeHtml(value) { return String(value ?? '').replace(/[&<>\"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',"'":'&#39;'}[char])); }
function money(value) { return new Intl.NumberFormat(undefined, {style:'currency',currency:'USD'}).format(Number(value || 0)); }
function timeText(value) { if (!value) return '—'; const d = new Date(value); return Number.isNaN(d.getTime()) ? value : d.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'}); }
function toast(message) { const node=$('toast'); node.textContent=message; node.classList.add('show'); clearTimeout(toastTimer); toastTimer=setTimeout(()=>node.classList.remove('show'),2800); }
async function api(path, options={}) { const response=await fetch(path,{credentials:'same-origin',headers:{'Content-Type':'application/json',...(options.headers||{})},...options}); const data=await response.json().catch(()=>({})); if(response.status===401){showLogin();throw new Error(data.detail||'Authentication required')} if(!response.ok) throw new Error(data.detail || `Request failed (${response.status})`); return data; }
function showLogin(){ $('loginOverlay').classList.remove('hidden'); }
$('loginForm').addEventListener('submit',async e=>{e.preventDefault();$('loginError').textContent='';try{await api('/api/auth/login',{method:'POST',body:JSON.stringify({username:$('loginUsername').value,password:$('loginPassword').value})});$('loginOverlay').classList.add('hidden');$('loginPassword').value='';if(socket){socket.close();socket=null;}refreshAll();connectSocket();}catch(err){$('loginError').textContent=err.message;}});

async function refreshAll() {
  try {
    const [status,markets,signals,trades,events,settings]=await Promise.all([
      api('/api/status'),api('/api/markets'),api('/api/signals?limit=30'),api('/api/paper-trades?limit=30'),api('/api/events?limit=20'),api('/api/settings')
    ]);
    currentSettings=settings; renderStatus(status); renderMarkets(markets); renderSignals(signals,status.config.paper_enabled); renderTrades(trades); renderActivity(events); renderSettings(settings);
    if (!selectedChartSymbol && markets.length) selectedChartSymbol=markets[0].symbol;
    if (selectedChartSymbol) await loadChart(selectedChartSymbol);
  } catch (error) { setFeed('offline','API unavailable'); console.error(error); }
}
function setFeed(kind,label) { const pill=$('feedPill'); pill.className=`feed-pill ${kind}`; pill.querySelector('span').textContent=label; }
function renderStatus(s) {
  const feed=s.feed||{}; setFeed(feed.connection_state==='streaming'?'online':feed.connected?'online':'offline', feed.connection_state||'offline');
  $('metricFeed').textContent=feed.connection_state==='streaming'?'Live':feed.connection_state==='connecting'?'Connecting':'Offline';
  $('feedSub').textContent=feed.last_tick_at?`Last tick ${timeText(feed.last_tick_at)}`:(feed.last_error||'Waiting for Deriv data');
  $('metricMarkets').textContent=(s.config?.selected_symbols||[]).length;
  $('metricSignals').textContent=String((s.strategies||[]).reduce((n,x)=>n+(x.signals||0),0));
  $('metricBalance').textContent=money(s.paper?.balance);
  $('paperClosed').textContent=String(s.paper?.closed_count ?? ((s.paper?.wins||0)+(s.paper?.losses||0)));  $('paperWinRate').textContent=`${s.paper?.win_rate||0}%`;
  $('paperPnl').textContent=money(s.paper?.pnl); $('paperPnl').className=(s.paper?.pnl||0)>=0?'positive':'negative'; $('paperOpen').textContent=String(s.paper?.open_count||0);
  $('paperEnabled').checked=!!s.config?.paper_enabled; $('autoPaper').checked=!!s.config?.auto_paper;
  $('pauseBtn').disabled=!!s.paused; $('resumeBtn').disabled=!s.paused || !!s.emergency_stop;
  $('stopBtn').disabled=!!s.emergency_stop;
}
function renderMarkets(markets) {
  const body=$('marketsBody');
  if (!markets.length) { body.innerHTML='<tr><td colspan="4" class="empty">No selected markets. Check connection and settings.</td></tr>'; return; }
  body.innerHTML=markets.map(m=>`<tr data-symbol="${escapeHtml(m.symbol)}" class="market-row"><td><button class="link-button symbol-name" data-chart="${escapeHtml(m.symbol)}">${escapeHtml(m.name||m.symbol)}</button><div class="muted">${escapeHtml(m.symbol)}</div></td><td class="quote">${m.price==null?'—':Number(m.price).toFixed(5)}</td><td class="${m.change_pct>=0?'positive':'negative'}">${m.change_pct>=0?'+':''}${Number(m.change_pct||0).toFixed(5)}%</td><td>${m.ticks_buffered||0}</td></tr>`).join('');
  body.querySelectorAll('[data-chart]').forEach(btn=>btn.addEventListener('click',()=>{selectedChartSymbol=btn.dataset.chart;loadChart(selectedChartSymbol)}));
  const latest=markets.map(m=>m.epoch||0).reduce((a,b)=>Math.max(a,b),0); if(latest) $('marketUpdated').textContent=`Last market tick ${new Date(latest*1000).toLocaleTimeString()}`;
  const select=$('backtestSymbol'); const prior=select.value; select.innerHTML=markets.map(m=>`<option value="${escapeHtml(m.symbol)}">${escapeHtml(m.name||m.symbol)} (${escapeHtml(m.symbol)})</option>`).join(''); if(markets.some(m=>m.symbol===prior))select.value=prior;
}
async function loadChart(symbol) {
  try { const points=await api(`/api/markets/${encodeURIComponent(symbol)}/history?limit=240`); $('chartSymbol').textContent=symbol; $('chartPrice').textContent=points.length?Number(points[points.length-1].price).toFixed(5):'—'; $('chartRange').textContent=points.length?`${points.length} ticks`:'No history'; drawChart(points); }
  catch(e) { console.warn(e); }
}
function drawChart(points) {
  const canvas=$('priceChart'),ctx=canvas.getContext('2d'),w=canvas.width,h=canvas.height; ctx.clearRect(0,0,w,h);
  ctx.strokeStyle='#edf0f5';ctx.lineWidth=1;for(let i=1;i<5;i++){const y=i*h/5;ctx.beginPath();ctx.moveTo(0,y);ctx.lineTo(w,y);ctx.stroke();}
  if(!points||points.length<2)return; const prices=points.map(p=>Number(p.price)),min=Math.min(...prices),max=Math.max(...prices),range=max-min||1; const pad=12;
  ctx.beginPath(); prices.forEach((v,i)=>{const x=pad+i*(w-2*pad)/(prices.length-1),y=h-pad-(v-min)/(range)*(h-2*pad);i?ctx.lineTo(x,y):ctx.moveTo(x,y)});ctx.strokeStyle='#4774e8';ctx.lineWidth=2.4;ctx.lineJoin='round';ctx.stroke();
  ctx.lineTo(w-pad,h-pad);ctx.lineTo(pad,h-pad);ctx.closePath();ctx.fillStyle='rgba(71,116,232,.08)';ctx.fill();
}
function renderSignals(rows,paperEnabled) {
  const body=$('signalsBody'); if(!rows.length){body.innerHTML='<tr><td colspan="7" class="empty">Waiting for strategy signals. The feed needs enough ticks to calculate indicators.</td></tr>';return;}
  body.innerHTML=rows.map(s=>`<tr><td>${timeText(s.created_at)}</td><td><b>${escapeHtml(s.symbol)}</b></td><td>${escapeHtml(s.strategy.replace('_',' '))}</td><td><span class="direction ${escapeHtml(s.direction)}">${escapeHtml(s.direction)}</span></td><td class="confidence">${(Number(s.confidence)*100).toFixed(1)}%</td><td>${Number(s.price).toFixed(5)}</td><td><button class="small-button" data-paper="${s.id}" ${paperEnabled?'':'disabled'}>Paper entry</button></td></tr>`).join('');
  body.querySelectorAll('[data-paper]').forEach(btn=>btn.addEventListener('click',async()=>{try{await api('/api/paper/open',{method:'POST',body:JSON.stringify({signal_id:Number(btn.dataset.paper)})});toast('Paper position opened');refreshAll()}catch(e){toast(e.message)}}));
}
function renderTrades(rows) {
  const body=$('paperBody');if(!rows.length){body.innerHTML='<tr><td colspan="8" class="empty">No paper positions yet.</td></tr>';return;}
  body.innerHTML=rows.map(t=>`<tr><td>${timeText(t.opened_at)}</td><td>${escapeHtml(t.symbol)}</td><td>${escapeHtml(t.strategy.replace('_',' '))}</td><td><span class="direction ${escapeHtml(t.direction)}">${escapeHtml(t.direction)}</span></td><td>${Number(t.entry_price).toFixed(5)}</td><td>${t.exit_price==null?'—':Number(t.exit_price).toFixed(5)}</td><td>${t.status==='OPEN'?`<span class="tag">OPEN · ${t.ticks_elapsed}/${t.duration_ticks}</span>`:t.outcome}</td><td class="${(t.pnl||0)>=0?'positive':'negative'}">${t.pnl==null?'—':money(t.pnl)}</td></tr>`).join('');
}
function renderActivity(rows) { const node=$('activityList');if(!rows.length){node.innerHTML='<div class="empty">No application events recorded yet.</div>';return;}node.innerHTML=rows.slice(0,14).map(e=>`<div class="activity-item"><span class="activity-bullet"></span><div><b>${escapeHtml(e.message||e.type||'Event')}</b><small>${timeText(e.at||e.created_at)} · ${escapeHtml((e.type||'event').replaceAll('_',' '))}</small></div></div>`).join(''); }
function renderSettings(s) {
  $('stakeInput').value=s.stake;$('payoutInput').value=Math.round(s.payout_rate*100);$('durationInput').value=s.duration_ticks;$('maxPositionsInput').value=s.max_open_positions;$('dailyLossInput').value=s.daily_loss_limit;
  document.querySelectorAll('input[name="strategy"]').forEach(input=>input.checked=s.enabled_strategies.includes(input.value));
  const choices=$('symbolChoices');if(choices.dataset.ready==='1')return;
  api('/api/symbols').then(symbols=>{if(!symbols.length){choices.innerHTML='<span class="muted">Symbol metadata is loading. Refresh once the feed connects.</span>';return;}choices.innerHTML=symbols.map(sy=>`<label><input type="checkbox" name="symbol" value="${escapeHtml(sy.symbol)}" ${s.selected_symbols.includes(sy.symbol)?'checked':''}> ${escapeHtml(sy.display_name||sy.symbol)}</label>`).join('');choices.dataset.ready='1';}).catch(()=>{});
}
$('settingsForm').addEventListener('submit',async e=>{e.preventDefault();try{const selected_symbols=[...document.querySelectorAll('input[name="symbol"]:checked')].map(x=>x.value);const enabled_strategies=[...document.querySelectorAll('input[name="strategy"]:checked')].map(x=>x.value);const payload={selected_symbols,enabled_strategies,stake:Number($('stakeInput').value),payout_rate:Number($('payoutInput').value)/100,duration_ticks:Number($('durationInput').value),max_open_positions:Number($('maxPositionsInput').value),daily_loss_limit:Number($('dailyLossInput').value)};await api('/api/settings',{method:'PUT',body:JSON.stringify(payload)});$('settingsMessage').textContent='Saved';toast('Settings saved. Feed is reconnecting to update subscriptions.');$('symbolChoices').dataset.ready='';refreshAll();}catch(err){$('settingsMessage').textContent=err.message;toast(err.message)}});
$('paperEnabled').addEventListener('change',async()=>{try{if(!$('paperEnabled').checked)$('autoPaper').checked=false;await api('/api/settings',{method:'PUT',body:JSON.stringify({paper_enabled:$('paperEnabled').checked,auto_paper:$('autoPaper').checked})});toast('Paper simulator setting updated');refreshAll()}catch(e){toast(e.message)}});
$('autoPaper').addEventListener('change',async()=>{try{if($('autoPaper').checked&&!$('paperEnabled').checked){$('autoPaper').checked=false;throw new Error('Enable the paper simulator first.')}await api('/api/settings',{method:'PUT',body:JSON.stringify({auto_paper:$('autoPaper').checked})});toast('Auto paper setting updated');}catch(e){toast(e.message)}});
$('pauseBtn').addEventListener('click',()=>control('/api/system/pause','Strategies paused'));
$('resumeBtn').addEventListener('click',()=>control('/api/system/resume','Strategies resumed'));
$('stopBtn').addEventListener('click',()=>{if(confirm('Emergency stop will halt new signals and new automatic paper entries. Continue?'))control('/api/system/emergency-stop','Emergency stop engaged')});
async function control(path,message){try{const res=await api(path,{method:'POST'});toast(res.message||message);refreshAll()}catch(e){toast(e.message)}}
$('refreshBtn').addEventListener('click',refreshAll);
$('resetPaperBtn').addEventListener('click',async()=>{const raw=prompt('Set the paper account balance (USD). Open paper positions must be settled first.','1000');if(raw===null)return;const balance=Number(raw);if(!Number.isFinite(balance)||balance<10||balance>1000000){toast('Enter a balance between 10 and 1,000,000');return;}try{await api('/api/paper/reset',{method:'POST',body:JSON.stringify({balance})});toast('Virtual balance reset');refreshAll()}catch(e){toast(e.message)}});
$('backtestForm').addEventListener('submit',async e=>{e.preventDefault();const button=$('backtestButton');button.disabled=true;button.textContent='Running…';$('backtestResult').textContent='Requesting historical ticks from Deriv…';try{const result=await api('/api/backtest',{method:'POST',body:JSON.stringify({symbol:$('backtestSymbol').value,strategy:$('backtestStrategy').value,count:Number($('backtestCount').value)})});$('backtestResult').innerHTML=`<div class="result-grid"><div><span>Simulated trades</span><b>${result.trades}</b></div><div><span>Win rate</span><b>${result.win_rate}%</b></div><div><span>Estimated P/L</span><b class="${result.estimated_pnl>=0?'positive':'negative'}">${money(result.estimated_pnl)}</b></div><div><span>Profit factor</span><b>${result.profit_factor??'—'}</b></div><div><span>History ticks</span><b>${result.history_ticks}</b></div></div><p><b>${escapeHtml(result.strategy_name)}</b> · ${result.wins} wins / ${result.losses} losses / ${result.draws} draws</p><p class="muted">${escapeHtml(result.methodology)}</p>`;}catch(err){$('backtestResult').textContent=err.message;}finally{button.disabled=false;button.textContent='Run historical replay'}});
function connectSocket(){const scheme=location.protocol==='https:'?'wss':'ws';socket=new WebSocket(`${scheme}://${location.host}/ws`);socket.onopen=()=>setFeed('online','Connected');socket.onmessage=e=>{try{const event=JSON.parse(e.data);if(event.type==='connection'){setFeed(event.status==='streaming'?'online':event.status==='reconnecting'?'offline':'',event.status);if(event.status==='streaming')refreshAll();}else if(event.type==='signal'){toast(`${event.direction} signal · ${event.symbol} · ${event.strategy}`);refreshAll();}else if(event.type==='paper_settled'||event.type==='paper_opened'){refreshAll();}}catch(err){console.warn(err)}};socket.onclose=e=>{if(e.code===4401){showLogin();return;}setFeed('offline','Reconnecting');setTimeout(connectSocket,3000)};socket.onerror=()=>socket.close();}
refreshAll();connectSocket();setInterval(refreshAll,8000);
