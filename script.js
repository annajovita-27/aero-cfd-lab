'use strict';
const el = id => document.getElementById(id);
const charts = {};
const names = ['alpha', 'velocity', 'density', 'chord', 'reynolds', 'mach'];
let csrf = '';
let person = null;
const status = message => {el('status').textContent = message;};
const authStatus = message => {el('authStatus').textContent = message;};
const inputs = () => Object.fromEntries(names.map(k => [k, Number(el(k).value)]));

async function api(path, options = {}) {
  const response = await fetch(path, {credentials:'same-origin',...options});
  let data;
  try {data = await response.json();} catch {throw Error('Invalid server response.');}
  if (!response.ok) throw Error(data.error || `Server error ${response.status}`);
  return data;
}
function post(path, obj) {
  return api(path,{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(obj)});
}
function chart(id, type, labels, datasets, xlabel, ylabel, reverse = false) {
  if (typeof Chart === 'undefined') throw Error('Chart.js unavailable. Check network connection.');
  if (charts[id]) charts[id].destroy();
  charts[id] = new Chart(el(id),{type,data:{labels,datasets},options:{responsive:true,maintainAspectRatio:false,
    scales:{x:{title:{display:true,text:xlabel}},y:{reverse,title:{display:true,text:ylabel}}}}});
}
const line = (label,data,color) => ({label,data,borderColor:color,backgroundColor:color,pointRadius:0,tension:.2});
function draw(c) {
  chart('cpChart','line',c.x_over_c.map(x => x.toFixed(2)),[line('Upper (schematic)',c.cp_upper,'#1686cf'),line('Lower (schematic)',c.cp_lower,'#ec8b26')],'x/c','Illustrative Cp',true);
  chart('clChart','line',c.angles,[line('Estimated CL',c.cls,'#1686cf')],'Angle of attack (°)','CL');
  chart('cdChart','line',c.angles,[line('Estimated CD',c.cds,'#ec8b26')],'Angle of attack (°)','CD');
  chart('machChart','bar',c.machs.map(m => `Mach ${m.toFixed(1)}`),[
    {label:'Incompressible CL',data:c.mach_cl0,backgroundColor:'#55c2ff'},
    {label:'PG-corrected CL',data:c.mach_cl,backgroundColor:'#164c78'}],'Mach number (scenario)','CL');
}
function show(r) {
  const data={clResult:r.cl.toFixed(4),clIncompressible:r.cl0.toFixed(4),clCorrected:r.cl.toFixed(4),
    pgFactor:r.pg.toFixed(4),cdResult:r.cd.toFixed(5),ldResult:r.ld.toFixed(2),qResult:`${r.q.toFixed(2)} Pa`,
    liftResult:`${r.lift.toFixed(2)} N/m`,dragResult:`${r.drag.toFixed(2)} N/m`};
  Object.entries(data).forEach(([id,v]) => el(id).textContent=v);
}
async function analyze() {
  try {status('Calculating...');const data=await post('/api/analyze',inputs());show(data.results);draw(data.curves);
    status('Analysis complete. Educational estimates only, not validated CFD.');}
  catch(error){status(error.message);}
}
async function updateSession(info) {
  person=info.user;csrf=info.csrf;
  el('authForm').hidden=Boolean(person);
  el('logoutBtn').hidden=!person;
  el('loggedInAs').textContent=person?`Signed in as ${person.username} (${person.role}).`:'Not signed in.';
  el('accountTitle').textContent=person?'Your account':'Sign in or create an account';
  const admin=Boolean(person && person.role==='admin');
  el('adminNav').hidden=!admin;
  el('adminPanel').hidden=!admin;
  await loadCases();
  if(admin) await loadAdmin();
}
async function loadCases() {
  const tbody=el('comparisonBody');tbody.replaceChildren();
  if(!person){const tr=tbody.insertRow();const td=tr.insertCell();td.colSpan=9;td.textContent='Log in to view your saved cases.';return;}
  try {
    const records=await api('/api/cases');
    if(!records.length){const tr=tbody.insertRow();const td=tr.insertCell();td.colSpan=9;td.textContent='No saved cases.';return;}
    for(const r of records){
      const tr=tbody.insertRow();
      [r.id,r.alpha.toFixed(1),r.velocity.toFixed(1),r.reynolds.toFixed(0),r.mach.toFixed(1),r.cl.toFixed(4),r.cd.toFixed(5),r.ld.toFixed(2)].forEach(v=>tr.insertCell().textContent=v);
      const button=document.createElement('button');button.type='button';button.className='delete';button.textContent='Delete';
      button.addEventListener('click',async()=>{try{await api(`/api/cases/${r.id}`,{method:'DELETE',headers:{'X-CSRF-Token':csrf}});await loadCases();status(`Deleted case ${r.id}.`);}catch(e){status(e.message);}});
      tr.insertCell().appendChild(button);
    }
  }catch(e){status(e.message);}
}
async function loadAdmin(){
  try{
    const data=await api('/api/admin/overview');
    el('adminCount').textContent=`${data.users.length} recent accounts | ${data.case_count} saved cases overall`;
    const userBox=el('adminUsers');userBox.replaceChildren();
    for(const u of data.users){const row=document.createElement('div');row.textContent=`#${u.id} ${u.username} (${u.role})`;userBox.appendChild(row);}
    const caseBox=el('adminCases');caseBox.replaceChildren();
    for(const c of data.cases){
      const row=document.createElement('div');row.append(document.createTextNode(`#${c.id} | ${c.username} | AoA ${c.alpha}° | Mach ${c.mach}`));
      const remove=document.createElement('button');remove.className='delete';remove.type='button';remove.textContent='Delete case';
      remove.addEventListener('click',async()=>{if(!confirm(`Delete case #${c.id}?`))return;
        try{await api(`/api/admin/cases/${c.id}`,{method:'DELETE',headers:{'X-CSRF-Token':csrf}});await loadAdmin();await loadCases();}catch(e){authStatus(e.message);}});
      row.append(remove);caseBox.appendChild(row);
    }
  }catch(e){authStatus(e.message);}
}
el('inputForm').addEventListener('submit',e=>{e.preventDefault();analyze();});
el('compareBtn').addEventListener('click',async()=>{
  if(!person){status('Please log in above to save analysis results.');el('account').scrollIntoView({behavior:'smooth'});return;}
  try{const r=await post('/api/cases',inputs());await loadCases();if(person.role==='admin')await loadAdmin();status(`Saved case #${r.id}.`);}catch(e){status(e.message);}
});
el('downloadBtn').addEventListener('click',()=>{if(!person){status('Log in to download your saved cases.');return;}window.location.href='/api/export';});
const credentials=()=>({username:el('username').value,password:el('password').value});
el('authForm').addEventListener('submit',async e=>{e.preventDefault();try{const res=await post('/api/login',credentials());await updateSession(res);authStatus('Successfully signed in.');el('password').value='';}catch(error){authStatus(error.message);}});
el('registerBtn').addEventListener('click',async()=>{try{const res=await post('/api/register',credentials());await updateSession(res);authStatus('Account created. You can now save results.');el('password').value='';}catch(error){authStatus(error.message);}});
el('logoutBtn').addEventListener('click',async()=>{try{await post('/api/logout',{});await updateSession(await api('/api/session'));authStatus('Signed out.');}catch(e){authStatus(e.message);}});
(async()=>{try{await updateSession(await api('/api/session'));}catch(e){authStatus(e.message);}await analyze();})();
