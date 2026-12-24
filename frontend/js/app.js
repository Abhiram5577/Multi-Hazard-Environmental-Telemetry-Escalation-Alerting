const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];let dashboardData=null,charts=[];
const titles={overview:'Overview dashboard',live:'Live monitoring',historical:'Historical data',sensors:'Sensor health',incidents:'Incidents & alerts',simulator:'Scenario simulator',reports:'Reports & exports',settings:'Application settings'};
async function api(path,opts={}){let r=await fetch('/api'+path,opts);if(r.status===401){location.replace('/login');throw new Error('Sign in required')}let d=await r.json().catch(()=>({error:'Unexpected server response'}));if(!r.ok)throw new Error(d.error||d.details?.join(', ')||'Request failed');return d}
function toast(s){let e=$('#toast');e.textContent=s;e.classList.add('show');setTimeout(()=>e.classList.remove('show'),3000)}function esc(v){return String(v??'—').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}function num(v,u=''){return v==null?'—':`${Number(v).toFixed(1)}${u}`}function badge(x){return `<span class="status s-${esc(x)}">${esc(x)}</span>`}function tier(x){return `<span class="tier s-${esc(x)}">${esc(x)}</span>`}
function go(p){history.pushState({},'',`?page=${p}`);renderPage(p)}window.onpopstate=()=>renderPage(new URLSearchParams(location.search).get('page')||'overview');
async function renderPage(page){page=titles[page]?page:'overview';if(page!=='live')stopSimulation();clearTimeout(sensorRefreshTimer);charts.forEach(c=>c.destroy());charts=[];$('#crumb').textContent=page.toUpperCase();$('#page-title').textContent=titles[page];$$('#nav a').forEach(a=>{const active=a.dataset.page===page;a.classList.toggle('active',active);if(active)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current')});$('#content').innerHTML='<div class="loading"><span class="spinner"></span> Loading…</div>';try{const d=await api('/dashboard');dashboardData=d;$('#updated').textContent=d.last_update?`Last reading ${new Date(d.last_update).toLocaleString()}`:'No readings';await ({overview:overview,live:live,historical:historical,sensors:sensors,incidents:incidents,simulator:simulator,reports:reports,settings:settings}[page])(d)}catch(e){$('#content').innerHTML=`<div class="card"><b>Could not load dashboard</b><p class="subtle">${esc(e.message)}</p><button class="btn" onclick="loadPage()">Retry</button></div>`}}
function loadPage(){renderPage(new URLSearchParams(location.search).get('page')||'overview')}
function metric(label,value,foot,icon){return `<div class="card"><span class="metric-icon">${icon}</span><div class="metric-label">${label}</div><div class="metric-val">${value}</div><div class="metric-foot">${foot}</div></div>`}
function table(headers,rows,empty='No records found'){return rows.length?`<div class="table-wrap"><table><thead><tr>${headers.map(h=>`<th>${h}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`:`<div class="empty">${empty}</div>`}
function riskDetails(r){
    const coverage=r.evidence==='Partial'?'Partial evidence (score is a lower bound)':r.evidence||'Unavailable';
    const count=r.confirmation_status==='Pending'?' '+r.qualifying+'/'+r.required:'';
    return '<div>Station risk: '+tier(r.risk_level)+' <small>'+esc(r.confirmation_status||'Unavailable')+esc(count)+'</small></div>'+
        '<div class="subtle">Reading: '+esc(r.raw_level||'Unavailable')+' | Score: '+esc(r.score==null?'Unavailable':r.score+'/7')+'</div>'+
        '<div class="subtle">'+esc(coverage)+'</div>'+
        '<div style="white-space:normal;min-width:220px;max-width:340px">'+esc(r.explanation||'No reliable observations yet.')+'</div>'+
        '<div class="subtle" style="white-space:normal">'+esc(r.confirmation_reason||'')+'</div>'+
        (r.risk_level==='Unavailable'&&r.confirmed_level&&r.confirmed_level!=='Unavailable'?'<div class="subtle">Previous confirmed tier: '+esc(r.confirmed_level)+'</div>':'');
}
const riskTiers=['Normal','Low','Moderate','High','Critical','Unavailable'];
const riskColors=['#209b8b','#5487cf','#d5a13e','#db7951','#c94b55','#95a3af'];
function overview(d){
    const m=d.metrics;
    const active=d.stations.filter(st=>st.sensor_status==='Active').length;
    const elevated=(d.risk_distribution.High||0)+(d.risk_distribution.Critical||0);
    const unavailable=d.risk_distribution.Unavailable||0;
    const rows=d.stations.map(st=>{
        const reading=d.readings.find(r=>r.station_id===st.id);
        return reading||{...st,source:'No readings',risk_level:st.risk_level||'Unavailable'};
    });
    const sourceLabel=!d.readings.length?'Awaiting telemetry':d.readings.every(r=>r.simulated)?'Simulated telemetry':d.readings.every(r=>r.source==='DEMONSTRATION')?'Demonstration telemetry':'Stored telemetry';
    const count=riskTiers.map(t=>d.risk_distribution[t]||0);
    $('#content').innerHTML=`
        <section class="overview-banner">
            <div class="overview-intro"><div class="overview-source"><span></span>${esc(sourceLabel)}</div>
                <h2>Environmental overview</h2><p>Monitor rainfall, river levels and weather across the India station network.</p>
                <div class="overview-actions"><button class="btn teal" onclick="go('live')">Live monitoring &rarr;</button><button class="btn secondary" onclick="go('simulator')">Explore scenarios</button></div>
            </div>
            <div class="network-summary">
                <div><span>Active sensors</span><strong>${active}<small> / ${m.station_count}</small></strong></div>
                <div><span>High / Critical stations</span><strong>${elevated}</strong></div>
                <div><span>Unavailable risk</span><strong>${unavailable}</strong></div>
            </div>
        </section>
        <div class="grid metrics overview-metrics">
            ${metric('MONITORING STATIONS',m.station_count,'Registered stations','&#8982;')}
            ${metric('AVG RAINFALL',num(m.rainfall_mm,' mm'),'Reliable current readings','&#9730;')}
            ${metric('AVG RIVER LEVEL',num(m.river_level_m,' m'),'Reliable current readings','&#8767;')}
            ${metric('AVG TEMPERATURE',num(m.temperature_c,' &deg;C'),'Reliable current readings','&#9728;')}
            ${metric('SENSOR HEALTH',m.sensor_health_pct+'%','Active station proportion','&#10003;')}
        </div>
        <div class="grid overview-primary">
            <section class="card map-card">
                <div class="section-head"><div><h2>Station network</h2><p class="subtle">India &middot; current station risk</p></div><span class="panel-chip">${m.station_count} stations</span></div>
                <div id="map" class="map"></div>
                <div class="map-key">${riskTiers.map((t,i)=>`<span><i class="dot" style="background:${riskColors[i]}"></i>${t}</span>`).join('')}</div>
            </section>
            <section class="card overview-risk">
                <div class="section-head"><div><h2>Risk distribution</h2><p class="subtle">Combined environmental tiers</p></div></div>
                <div class="risk-visual"><div class="chartbox"><canvas id="riskchart" aria-label="Risk tier distribution" role="img"></canvas></div><div class="risk-total"><strong>${m.station_count}</strong><small>Stations</small></div></div>
                <div id="risklegend" class="legend risk-legend">${riskTiers.map((t,i)=>`<span><i class="dot" style="background:${riskColors[i]}"></i>${t}<b>${count[i]}</b></span>`).join('')}</div>
            </section>
        </div>
        <div class="grid overview-secondary">
            <section class="card trend-card">
                <div class="section-head"><div><h2>Environmental trends</h2><p class="subtle">Chronological observations &middot; ${esc([...d.stations].sort((a,b)=>a.id.localeCompare(b.id))[0]?.station_name||"First station")}</p></div><button class="btn secondary" onclick="go('live')">View live &rarr;</button></div>
                <div class="trendbox">${d.trends.length?'<canvas id="trend" aria-label="Rainfall and river level trends" role="img"></canvas>':`<div class="chart-empty"><span aria-hidden="true">&#8767;</span><strong>No readings yet</strong><p>Start a simulated cycle to display environmental trends.</p><button class="btn secondary" onclick="go('live')">Open live monitoring</button></div>`}</div>
            </section>
            <section class="card recent-alerts">
                <div class="section-head"><div><h2>Recent alerts</h2><p class="subtle">Latest locally logged notifications</p></div><button class="btn secondary" onclick="go('incidents')">All alerts &rarr;</button></div>
                ${d.alerts.length?`<ul class="alert-list">${d.alerts.slice(0,5).map(a=>`<li><div><strong>${esc(a.station_name)}</strong><small>${esc(new Date(a.created_at).toLocaleString())}</small></div><div>${tier(a.risk_level)} ${badge(a.status)}</div></li>`).join('')}</ul>`:`<div class="chart-empty"><span aria-hidden="true">&#9873;</span><strong>No alerts yet</strong><p>Confirmed hazardous escalation will appear here.</p><button class="btn secondary" onclick="go('simulator')">Open scenario simulator</button></div>`}
            </section>
        </div>
        <section class="card station-card">
            <div class="section-head"><div><h2>Station snapshot</h2><p class="subtle">Latest stored readings, source and risk explanation</p></div><button class="btn secondary" onclick="go('sensors')">Sensor health &rarr;</button></div>
            ${table(['STATION','RAINFALL','RIVER LEVEL','TEMPERATURE','COMBINED RISK / REASON','SENSOR'],rows.map(r=>`<tr><td><strong>${esc(r.station_name)}</strong><div class="station-location">${esc(r.state)}</div><small class="source-label">${esc(r.source)}</small></td><td>${num(r.rainfall_mm,' mm')}</td><td>${num(r.river_level_m,' m')}</td><td>${num(r.temperature_c,' &deg;C')}</td><td><details class="station-risk"><summary>${tier(r.risk_level)} <small>${esc(r.confirmation_status||"Awaiting evidence")}${r.confirmation_status==="Pending"?" "+esc(r.qualifying)+"/"+esc(r.required):""}</small></summary>${riskDetails(r)}</details></td><td>${badge(r.sensor_status)}</td></tr>`))}
        </section>`;
    if(window.L){
        const map=L.map('map',{scrollWheelZoom:false}).setView([22.7,79.2],4);
        L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{attribution:'&copy; OpenStreetMap'}).addTo(map);
        const points=[];
        for(const st of d.stations){
            if(st.latitude==null||st.longitude==null)continue;
            points.push([st.latitude,st.longitude]);
            L.circleMarker([st.latitude,st.longitude],{radius:8,color:'#fff',weight:2,fillColor:riskColors[riskTiers.indexOf(st.risk_level)]||riskColors[5],fillOpacity:1}).addTo(map)
                .bindPopup(`<b>${esc(st.station_name)}</b><br>${esc(st.state)} &middot; ${esc(st.basin)}<br>Risk: ${esc(st.risk_level)}<br>Sensor: ${esc(st.sensor_status)}`);
        }
        if(points.length>1)map.fitBounds(points,{padding:[25,25],maxZoom:6});
    }else $('#map').innerHTML='<div class="chart-empty"><strong>Map unavailable offline</strong><p>Station locations remain available below.</p></div>';
    if(window.Chart){
        charts.push(new Chart($('#riskchart'),{type:'doughnut',data:{labels:riskTiers,datasets:[{data:count,backgroundColor:riskColors,borderWidth:3,borderColor:'#fff'}]},options:{responsive:true,maintainAspectRatio:false,animation:false,cutout:'76%',plugins:{legend:{display:false}}}}));
        if(d.trends.length){
            const options=chartOpts();
            options.scales.y.title={display:true,text:'Rainfall (mm)'};
            options.scales.river={position:'right',grid:{drawOnChartArea:false},title:{display:true,text:'River level (m)'},ticks:{font:{size:10}}};
            charts.push(new Chart($('#trend'),{type:'line',data:{labels:d.trends.map(r=>new Date(r.observed_at).toLocaleString()),datasets:[{label:'Rainfall (mm)',data:d.trends.map(r=>r.rainfall_mm),borderColor:'#3678ad',backgroundColor:'#3678ad18',fill:true,tension:.25,yAxisID:'y'},{label:'River level (m)',data:d.trends.map(r=>r.river_level_m),borderColor:'#209b8b',tension:.25,yAxisID:'river'}]},options}));
        }
    }else{
        $('.risk-visual').classList.add('chart-offline');
        if($('#trend'))$('#trend').parentElement.textContent='Charts unavailable offline';
    }
}
function chartOpts(){return{responsive:true,maintainAspectRatio:false,plugins:{legend:{labels:{boxWidth:8,font:{size:9}}}},scales:{x:{grid:{display:false},ticks:{font:{size:9}}},y:{grid:{color:'#eef1f5'},ticks:{font:{size:9}}}}}}
function live(d){$('#content').innerHTML=`<div class="callout"><b>SIMULATED MODE AVAILABLE</b> — each generated reading is labeled SIMULATED. Use “Run simulated cycle” to generate explicitly simulated readings.</div><div class="toolbar"><button class="btn teal" onclick="runCycle()" ${cycleBusy||simulationRunning?"disabled":""}>⟳ Run simulated cycle</button><button class="btn secondary" onclick="toggleLive()" ${cycleBusy&&!simulationRunning?"disabled":""}>${simulationRunning?"Stop":"Start"} simulation</button><span class="subtle">Active stations only. Browser-driven timer (stops if you leave or close this tab; server health monitor runs independently). Interval: ${d.refresh_seconds}s after each completed cycle. ${cycleBusy?"Saving readings...":simulationRunning?"Running":"Stopped"}.</span></div><div class="card"><div class="section-head"><h2>Latest telemetry</h2><span class="subtle">${d.readings.length} reporting stations</span></div>${table(['STATION','LOCATION','RAINFALL','RIVER LEVEL','TEMP','HUMIDITY','WIND','TIMESTAMP','SOURCE','SENSOR','COMBINED RISK / REASON'],d.readings.map(r=>`<tr><td>${esc(r.station_name)}</td><td>${esc(r.state)} · ${esc(r.basin)}</td><td>${num(r.rainfall_mm,' mm')}</td><td>${num(r.river_level_m,' m')}</td><td>${num(r.temperature_c,' °C')}</td><td>${num(r.humidity_pct,'%')}</td><td>${num(r.wind_speed_kmh,' km/h')}</td><td>${new Date(r.observed_at).toLocaleString()}</td><td>${r.simulated?badge('SIMULATED'):esc(r.source)}</td><td>${badge(r.sensor_status)}</td><td>${riskDetails(r)}</td></tr>`))}</div>`}
let simulationRunning=false, cycleBusy=false, simulationTimer=null;
const isLivePage=()=>new URLSearchParams(location.search).get('page')==='live';
async function runCycle(){
    if(cycleBusy || !isLivePage()) return;
    cycleBusy=true;
    live(dashboardData);
    try{
        const result=await api('/simulator/cycle',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
        const fresh=await api('/dashboard');
        if(isLivePage()){
            dashboardData=fresh;
            $('#updated').textContent='Last reading '+new Date(fresh.last_update).toLocaleString();
        }
        toast(result.saved.length+' simulated readings saved');
    }catch(e){stopSimulation();toast(e.message)}
    finally{
        cycleBusy=false;
        if(isLivePage()) live(dashboardData);
    }
}
function stopSimulation(){
    simulationRunning=false;
    clearTimeout(simulationTimer);
    simulationTimer=null;
}
async function scheduledCycle(){
    if(!simulationRunning || !isLivePage()){stopSimulation();return}
    await runCycle();
    if(simulationRunning && isLivePage()){
        simulationTimer=setTimeout(scheduledCycle,dashboardData.refresh_seconds*1000);
    }
}
function toggleLive(){
    if(simulationRunning){stopSimulation();live(dashboardData);return}
    if(cycleBusy)return;
    simulationRunning=true;
    scheduledCycle();
}

async function historical(){window.histQuery='';let d=await api('/historical');window.histRows=d.rows;$('#content').innerHTML=`<div class="callout"><b>DATA INTEGRITY</b> — no verified IMD, CWC or ERA5 archive is bundled. Current records are demonstration or user-uploaded. Import CSV columns: station_id, observed_at, rainfall_mm, river_level_m, temperature_c, humidity_pct, wind_speed_kmh, source.</div><div class="card"><div class="filters"><input class="input" type="date" id="start"><input class="input" type="date" id="end"><select id="state"><option value="">All states</option>${[...new Set(d.stations.map(s=>s.state))].map(x=>`<option>${esc(x)}</option>`)}</select><select id="basin"><option value="">All basins</option>${[...new Set(d.stations.map(s=>s.basin))].map(x=>`<option>${esc(x)}</option>`)}</select><select id="station"><option value="">All stations</option>${d.stations.map(s=>`<option value="${esc(s.id)}">${esc(s.station_name)}</option>`)}</select><button class="btn" onclick="filterHistory()">Apply filters</button><button class="btn secondary" onclick="downloadHistory()">Download CSV</button></div><div class="filters"><label class="input">Upload CSV <input type="file" id="csvfile" accept=".csv" style="max-width:180px"></label><button class="btn secondary" onclick="uploadHistory()">Import rows</button><select id="parameter"><option value="">All parameters</option>${["rainfall_mm","river_level_m","temperature_c","humidity_pct","wind_speed_kmh"].map(k=>`<option>${k}</option>`).join("")}</select><select id="frequency"><option value="">All frequencies</option><option value="daily">Daily</option><option value="hourly">Hourly</option></select><span class="subtle">${d.rows.length} rows returned</span></div><div id="history-table"></div></div><div class="card" style="margin-top:16px"><div class="section-head"><h2>Historical data preview</h2><span class="subtle">Available records only · no fabricated observations</span></div><div class="trendbox"><canvas id="histchart"></canvas></div></div>`;drawHistory(d.rows);historyControls(d)}
function historyControls(d){const box=document.createElement("div");box.className="toolbar";box.innerHTML=`<button class="btn secondary" onclick="filterHistory(${d.page-1})" ${d.page<=1?"disabled":""}>Previous</button> Page ${d.page} · ${d.total} records <button class="btn secondary" onclick="filterHistory(${d.page+1})" ${d.page*100>=d.total?"disabled":""}>Next</button> · Missing expected intervals: ${d.gaps.reduce((sum,g)=>sum+g.count,0)}`;$("#history-table").append(box)}
function drawHistory(rows){$('#history-table').innerHTML=table(['TIME','STATION','STATE','BASIN','RAINFALL','RIVER','TEMP','SOURCE','VALIDITY'],rows.map(r=>`<tr><td>${esc(new Date(r.observed_at).toLocaleString())}</td><td>${esc(r.station_name)}</td><td>${esc(r.state)}</td><td>${esc(r.basin)}</td><td>${num(r.rainfall_mm,' mm')}</td><td>${num(r.river_level_m,' m')}</td><td>${num(r.temperature_c,' °C')}</td><td>${r.simulated?badge('SIMULATED'):esc(r.source)}</td><td>${badge(r.status)}</td></tr>`),'No observations match. Upload a CSV or adjust filters.');let x=[...rows].reverse().slice(-30);let c=$('#histchart');if(c && window.Chart){Chart.getChart(c)?.destroy()}if(c && window.Chart)charts.push(new Chart(c,{type:'line',data:{labels:x.map(r=>new Date(r.observed_at).toLocaleDateString()),datasets:[{label:'Rainfall mm',data:x.map(r=>r.rainfall_mm),borderColor:'#397de0',tension:.3},{label:'River level m',data:x.map(r=>r.river_level_m),borderColor:'#1aafa2',tension:.3}]},options:chartOpts()}))}
async function filterHistory(page=1){let q=new URLSearchParams;for(let [id,k]of [['start','start'],['end','end'],['state','state'],['basin','basin'],['station','station_id'],['parameter','parameter'],['frequency','frequency']]){let v=$('#'+id).value;if(v)q.set(k,v)}q.set("page",page);window.histQuery=q.toString();let d=await api('/historical?'+q);window.histRows=d.rows;drawHistory(d.rows);historyControls(d)}function downloadHistory(){location.href='/api/reports/historical.csv?'+(window.histQuery||'')}
async function uploadHistory(){let f=$('#csvfile').files[0];if(!f)return toast('Choose a CSV file first');let fd=new FormData;fd.append('file',f);try{let r=await fetch('/api/historical/upload',{method:'POST',body:fd});if(r.status===401){location.replace('/login');throw new Error('Sign in required')}let d=await r.json();if(!r.ok)throw new Error(d.error);toast(`Imported ${d.inserted} rows · ${d.errors.length} skipped`);renderPage('historical')}catch(e){toast(e.message)}}
let sensorRefreshTimer=null;
async function sensors(){let d=await api('/sensors');if(new URLSearchParams(location.search).get('page')!=='sensors')return;$('#content').innerHTML=`<div class="grid metrics">${metric('ACTIVE',d.sensors.filter(s=>s.sensor_status==='Active').length,'Current sensor state','✓')}${metric('INACTIVE',d.sensors.filter(s=>s.sensor_status==='Inactive').length,'Manually disabled','–')}${metric('MISSING',d.sensors.filter(s=>s.sensor_status==='Missing').length,'Heartbeat timeout or no reading','?')}${metric('STALE',d.sensors.filter(s=>s.sensor_status==='Stale').length,`Timeout ${d.settings.sensor_timeout_minutes} min`,'◷')}${metric('INVALID',d.sensors.filter(s=>s.sensor_status==='Invalid').length,'Last reading failed validation','!')}</div><div class="card"><div class="section-head"><h2>Sensor inventory</h2><button class="btn secondary" onclick="go('settings')">Configure timeout →</button></div>${table(['STATION ID','STATION','STATE','RIVER BASIN','LAST HEARTBEAT','LAST OBSERVATION','STATUS','ACTION'],d.sensors.map(s=>`<tr><td>${esc(s.id)}</td><td>${esc(s.station_name)}</td><td>${esc(s.state)}</td><td>${esc(s.basin)}</td><td>${s.last_heartbeat?new Date(s.last_heartbeat).toLocaleString():'—'}</td><td>${s.last_observation?new Date(s.last_observation).toLocaleString():'None'}</td><td>${badge(s.sensor_status)}</td><td><button class="btn secondary sensor-toggle" data-id="${esc(s.id)}" data-active="${s.active?0:1}">${s.active?"Disable":"Enable"}</button></td></tr>`))}</div>`;
    $$('.sensor-toggle').forEach(button=>button.onclick=async()=>{
        try{
            await api('/sensors/'+encodeURIComponent(button.dataset.id)+'/active',
                {method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({active:button.dataset.active==='1'})});
            await sensors();
        }catch(e){toast(e.message)}
    });
    clearTimeout(sensorRefreshTimer);
    if(new URLSearchParams(location.search).get('page')==='sensors'){
        sensorRefreshTimer=setTimeout(async()=>{
            if(new URLSearchParams(location.search).get('page')!=='sensors')return;
            try{await sensors()}catch(e){toast(e.message)}
        },d.settings.refresh_seconds*1000);
    }
}
function localTime(value){
    return value?esc(new Date(value).toLocaleString()):'—';
}
function indicatorEvidence(details){
    const items=Object.entries(details.indicators||{});
    return items.length?items.map(([name,item])=>esc(name.replaceAll('_',' '))+': '+esc(item.value??'Unavailable')+
        ' '+esc(item.unit)+' ('+esc(item.severity)+', '+esc(item.points??'—')+' points)').join(' | '):'';
}
async function incidents(selectedId=null){
    const [list,alerts]=await Promise.all([api('/incidents'),api('/alerts')]);
    if(new URLSearchParams(location.search).get('page')!=='incidents')return;
    const ongoing=list.filter(i=>i.environment_status==='Ongoing').length;
    const recovered=list.filter(i=>i.environment_status==='Recovered').length;
    $('#content').innerHTML='<div class="callout">Confirmed High/Critical hazards open an incident. Local alerts follow notification settings. Environmental recovery follows the risk engine; administrative resolution is tracked separately. SIMULATED and LOGGED alerts are local records.</div>'+
        '<div class="card incident-card"><div class="section-head"><h2>Incident history</h2><span class="subtle">'+ongoing+' ongoing | '+recovered+' recovered | '+list.length+' total</span></div>'+
        table(['INCIDENT ID / STATION','ENVIRONMENT','LAST CONFIRMED / PEAK','OPENED / LAST CHANGE','MANUAL STATUS','LOCAL ALERTS','HISTORY'],
            list.map(i=>'<tr class="incident-row" data-id="'+esc(i.id)+'"><td class="incident-id"><strong>'+esc(i.station_name)+'</strong><br><small>'+esc(i.station_id)+' | '+esc(i.state)+'<br>'+esc(i.id)+'</small></td>'+
            '<td>'+badge(i.environment_status)+(i.recovered_at?'<br><small>'+localTime(i.recovered_at)+'</small>':'')+'</td>'+
            '<td>'+tier(i.episode_tier)+' / '+tier(i.peak_tier)+'</td><td>'+localTime(i.created_at)+'<br><small>'+localTime(i.last_change_at)+'</small></td>'+
            '<td><select class="incident-resolution" aria-label="Manual incident status" data-id="'+esc(i.id)+'">'+
            ['Open','Investigating','Resolved'].map(status=>'<option'+(status===i.resolution_status?' selected':'')+'>'+status+'</option>').join('')+
            '</select>'+(i.manual_updated_at?'<br><small>'+localTime(i.manual_updated_at)+'</small>':'')+'</td><td>'+esc(i.alert_count)+'</td><td><button class="btn secondary incident-history" data-id="'+esc(i.id)+'">View history</button></td></tr>'),
            'No confirmed environmental incidents yet.')+'</div><div id="incident-detail"></div>'+
        '<div class="card incident-card"><div class="section-head"><h2>Local alert history</h2><span class="subtle">'+alerts.length+' logged</span></div>'+
        table(['INCIDENT ID / STATION','LOGGED AT','OBSERVATION','SEVERITY','REASON','STATUS'],
            alerts.map(a=>'<tr><td class="incident-id"><strong>'+esc(a.station_name)+'</strong><br><small>'+esc(a.incident_id)+'</small></td>'+
            '<td>'+localTime(a.created_at)+'</td><td>'+localTime(a.observed_at)+'</td><td>'+tier(a.risk_level)+'</td>'+
            '<td class="incident-reason">'+esc(a.message)+'</td><td>'+badge(a.status)+'</td></tr>'),
            'No local alerts logged.')+'</div>';
    $$('.incident-resolution').forEach(select=>select.onchange=async()=>{
        try{
            await api('/incidents/'+encodeURIComponent(select.dataset.id),{method:'PATCH',headers:{'Content-Type':'application/json'},
                body:JSON.stringify({resolution_status:select.value})});
            toast('Manual incident status updated');
            await incidents(select.dataset.id);
        }catch(e){toast(e.message);await incidents()}
    });
    $$('.incident-history').forEach(button=>button.onclick=()=>showIncidentHistory(list.find(i=>i.id===button.dataset.id)));
    if(selectedId){const selected=list.find(i=>i.id===selectedId);if(selected)await showIncidentHistory(selected)}
}
async function showIncidentHistory(incident){
    const panel=$('#incident-detail');
    if(!panel)return;
    panel.innerHTML='<div class="card incident-card">Loading incident history…</div>';
    try{
        const events=await api('/incidents/'+encodeURIComponent(incident.id)+'/events');
        if(!panel.isConnected)return;
        panel.innerHTML='<div class="card incident-card"><div class="section-head"><h2>'+esc(incident.station_name)+' | Incident timeline</h2><button class="btn secondary" id="close-history">Close history</button></div>'+
            '<p class="incident-id">'+esc(incident.id)+' | '+esc(incident.hazard_type)+' | '+badge(incident.environment_status)+' | Manual: '+badge(incident.resolution_status)+'</p>'+
            '<p class="incident-reason">'+esc(incident.latest_reason)+'</p>'+
            table(['TIME','EVENT','TIER','OBSERVATION / EVIDENCE'],
                events.map(event=>{
                    const details=event.details||{};
                    const evidence=indicatorEvidence(details);
                    return '<tr><td>'+localTime(event.stamp)+'</td><td><strong>'+esc(event.event)+'</strong></td><td>'+tier(event.tier)+'</td>'+
                        '<td class="incident-reason">'+esc(details.reason||'Original event details unavailable (legacy record).')+
                        (evidence?'<br><small>'+evidence+'</small>':'')+
                        (details.observed_at?'<br><small>Observation: '+localTime(details.observed_at)+' | '+esc(details.source)+'</small>':'')+
                        (details.notification_status?'<br>'+badge(details.notification_status):'')+
                        (details.notification_reason?'<br><small>'+esc(details.notification_reason)+'</small>':'')+
                        (event.alert_id!=null?'<br><small>Alert ID: '+esc(event.alert_id)+'</small>':'')+'</td></tr>';
                }), 'No transition events were recorded for this legacy incident.')+'</div>';
        $('#close-history').onclick=()=>panel.replaceChildren();
    }catch(e){if(panel.isConnected)panel.textContent=e.message}
}
let scenarioBusy=false;
async function simulator(){
    const catalog=await api('/simulator/scenarios');
    if(new URLSearchParams(location.search).get('page')!=='simulator')return;
    const stations=dashboardData.stations.filter(station=>station.active);
    $('#content').innerHTML='<div class="callout"><b>SIMULATOR</b> | All samples are synthetic. Scenarios operate on the selected station and persist local readings, health results and incidents. Example tiers assume the default educational thresholds. Multi-reading plans run immediately using the configured confirmation count.</div>'+
        '<div class="pagegrid"><div class="card wide"><div class="section-head"><h2>Select a scenario</h2><select id="simstation" aria-label="Simulation station">'+
        stations.map(station=>'<option value="'+esc(station.id)+'">'+esc(station.station_name)+' | '+esc(station.state)+'</option>').join('')+
        '</select></div><div class="scenario-grid">'+
        catalog.map(item=>'<button class="scenario" data-scenario="'+esc(item.id)+'" '+(!stations.length||scenarioBusy?'disabled':'')+'><strong>'+esc(item.title)+'</strong><span>'+esc(item.description)+'</span></button>').join('')+
        '</div></div><div class="card wide"><div class="section-head"><h2>Latest scenario result</h2><span class="subtle">Actual local execution</span></div><div id="simresult" class="result-box">'+
        (stations.length?'No scenario has been run this session.':'Enable a monitoring station to run a scenario.')+'</div></div></div>';
    $$('.scenario').forEach(button=>button.onclick=()=>runScenario(button.dataset.scenario));
}
function scenarioMeasurements(step){
    const packet=step.submitted_packet;
    if(!packet)return 'No observation submitted';
    return 'Rain '+num(packet.rainfall_mm,' mm')+' | River '+num(packet.river_level_m,' m')+
        ' | Temp '+num(packet.temperature_c,' °C')+' | Humidity '+num(packet.humidity_pct,'%')+' | Wind '+num(packet.wind_speed_kmh,' km/h');
}
async function runScenario(key){
    if(scenarioBusy || !$('#simstation')?.value)return;
    const panel=$('#simresult');
    const station=$('#simstation').value;
    scenarioBusy=true;
    $('#simstation').disabled=true;
    $$('.scenario').forEach(button=>button.disabled=true);
    panel.textContent='Running scenario through ingestion and risk assessment…';
    try{
        const d=await api('/simulator/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({scenario:key,station_id:station})});
        if(!panel.isConnected)return;
        const history=table(['STEP / ACTION','SUBMITTED TELEMETRY','HEALTH','OBSERVED RISK','CONFIRMED / STATUS','INCIDENT EVENT','LOCAL ALERT'],
            d.steps.map(step=>'<tr><td><b>'+esc(step.step)+'. '+esc(step.stage)+'</b><br>'+esc(step.action)+
                (step.id!=null?'<br>Reading ID '+esc(step.id):step.rejection_id!=null?'<br>Rejected packet '+esc(step.rejection_id):'')+'</td>'+
                '<td class="incident-reason">'+esc(scenarioMeasurements(step))+
                (step.submitted_packet?'<br><small>Observed: '+localTime(step.submitted_packet.observed_at)+'</small>':'')+
                (step.received_at?'<br><small>Received: '+localTime(step.received_at)+'</small>':'')+'</td>'+
                '<td>'+badge(step.sensor_status)+'</td><td>'+tier(step.raw_level)+'<br>Score '+esc(step.score??'Unavailable')+'</td>'+
                '<td>'+tier(step.confirmed_level||step.risk_level)+'<br>'+esc(step.confirmation_status)+
                (step.confirmation_status==='Pending'?' ('+esc(step.qualifying+'/'+step.required)+')':'')+'</td>'+
                '<td class="incident-id">'+esc(step.incident_event||'No change')+
                (step.affected_incident_id?'<br><small>'+esc(step.affected_incident_id)+'</small>':'')+'</td>'+
                '<td class="incident-reason"><strong>'+esc(step.alert_outcome)+'</strong>'+
                (step.alert_id!=null?' | ID '+esc(step.alert_id):'')+'<br>'+esc(step.notification_reason||'')+'</td></tr>'));
        panel.innerHTML='<b>'+esc(d.scenario.replaceAll('_',' ').toUpperCase())+'</b> | '+esc(d.station_name)+' | SIMULATED | '+badge(d.sensor_status)+
            '<p><strong>Run summary</strong> | '+esc(d.readings_saved)+' readings saved | '+esc(d.rejected_packets)+' rejected | '+
            '<strong>Alerts logged: '+esc(d.alert_ids.length)+'</strong> | '+esc(d.incidents_opened.length)+' incidents opened | '+esc(d.incidents_recovered.length)+' recovered</p>'+
            '<p class="subtle">Persistence: '+esc(d.persistence_count)+' | Notifications: '+esc(d.alerts_enabled?d.alert_minimum_tier+' and above':'Disabled')+
            ' | Started '+localTime(d.started_at)+'</p>'+
            riskDetails(d)+'<p>'+indicatorEvidence(d)+'</p>'+
            (d.action==='Heartbeat timeout'?'<p>Last heartbeat: '+localTime(d.last_heartbeat)+' | Last observation: '+localTime(d.last_observation)+'</p>':'')+
            history+'<p class="subtle">Every row shows the result of an actual local operation. Alert counters cover this scenario run only.</p>';
        toast('Scenario processed by risk engine');
    }catch(e){if(panel.isConnected)panel.textContent=e.message;toast(e.message)}
    finally{
        scenarioBusy=false;
        const select=$('#simstation');
        if(select){select.disabled=false;$$('.scenario').forEach(button=>button.disabled=!select.options.length)}
    }
}
async function reports(){await api('/reports');$('#content').innerHTML=`<div class="callout">Exports reflect records stored locally in SQLite. PDF and CSV files are generated on request and saved in the Reports folder.</div><div class="pagegrid">${[['daily','Daily report','Latest available environmental readings'],['historical','Historical data report','Imported and demonstration readings'],['incidents','Incident report','Incident lifecycle history'],['alerts','Alert report','Local alert history'],['sensors','Sensor health report','Station inventory and heartbeat']].map(x=>`<div class="card"><div class="section-head"><h2>${x[1]}</h2><span class="subtle">${x[2]}</span></div><div class="toolbar"><a class="btn" href="/api/reports/${x[0]}.csv">Download CSV</a><a class="btn secondary" href="/api/reports/${x[0]}.pdf">Download PDF</a></div></div>`).join('')}</div>`}
async function settings(){let matrix=await api('/severity-matrix'),s=matrix.settings;let fields=[['rain_low_mm','Rainfall · Low threshold (mm)'],['rain_moderate_mm','Rainfall · Moderate threshold (mm)'],['rain_high_mm','Rainfall · High threshold (mm)'],['river_low_m','River · Low threshold (m)'],['river_moderate_m','River · Moderate threshold (m)'],['river_high_m','River · High threshold (m)'],['temperature_high_c','High temperature threshold (°C)'],['heartbeat_timeout_minutes','Heartbeat timeout (minutes)'],['sensor_timeout_minutes','Stale-data timeout (minutes)'],['persistence_count','Consecutive matching readings for tier changes'],['refresh_seconds','Dashboard refresh interval (seconds)']];$('#content').innerHTML=`<div class="callout"><b>CONFIGURATION</b> — thresholds are educational settings and must not be interpreted as official or universal hazard limits. Individual rainfall and river thresholds award 1, 2 or 3 points. High temperature awards 1 point. Humidity and wind are display only. Rainfall is accumulated mm per reading (compare readings with the same accumulation interval); river levels are meters relative to the station datum.</div><div class="card"><div class="section-head"><h2>Risk and data settings</h2><span class="subtle">Saved to local SQLite</span></div><p><strong>Individual vs. Combined Risk:</strong> Each indicator is scored separately (Rainfall/River: 0–3 pts; Temperature: 0–1 pt), and their sum (0–7 pts) determines the <b>Combined risk</b>: Normal 0 | Low 1 | Moderate 2-3 | High 4-5 | Critical 6-7.</p><p>Station river overrides (m): ${matrix.river_overrides.map(r=>esc(r.station)+": "+[r.low,r.moderate,r.high].join(" / ")).join("; ")||"None"}</p><div class="formgrid">${fields.map(f=>`<div class="field"><label>${f[1]}</label><input class="input" id="cfg-${f[0]}" type="number" min="${f[0]==="temperature_high_c"?-60:0}" step="any" value="${esc(s[f[0]])}"></div>`).join('')}<div class="field"><label>Generate alerts</label><select id="cfg-alerts_enabled"><option value="true" ${s.alerts_enabled?'selected':''}>Enabled</option><option value="false" ${!s.alerts_enabled?'selected':''}>Disabled</option></select></div><div class="field"><label>Minimum local alert tier</label><select id="cfg-alert_minimum_tier"><option value="High" ${s.alert_minimum_tier==="High"?"selected":""}>High and Critical</option><option value="Critical" ${s.alert_minimum_tier==="Critical"?"selected":""}>Critical only</option></select></div></div><div style="margin-top:16px"><button class="btn" onclick="saveSettings()">Save settings</button></div></div>`}
async function saveSettings(){let keys=['rain_low_mm','rain_moderate_mm','rain_high_mm','river_low_m','river_moderate_m','river_high_m','temperature_high_c','sensor_timeout_minutes','heartbeat_timeout_minutes','persistence_count','refresh_seconds'];let d=Object.fromEntries(keys.map(k=>[k,Number($('#cfg-'+k).value)]));d.alerts_enabled=$('#cfg-alerts_enabled').value==='true';d.alert_minimum_tier=$('#cfg-alert_minimum_tier').value;try{await api('/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)});toast('Settings saved');}catch(e){toast(e.message)}}
function csvDownload(rows,name){if(!rows.length)return toast('No rows to download');let keys=Object.keys(rows[0]),q=x=>'"'+String(x??'').replaceAll('"','""')+'"',blob=new Blob([keys.join(',')+'\r\n'+rows.map(r=>keys.map(k=>q(r[k])).join(',')).join('\r\n')],{type:'text/csv'}),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=name;a.click();URL.revokeObjectURL(a.href)}
$('#nav').addEventListener('click',e=>{let a=e.target.closest('a[data-page]');if(a){e.preventDefault();go(a.dataset.page)}});renderPage(new URLSearchParams(location.search).get('page')||'overview');
