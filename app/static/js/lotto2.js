(() => {
'use strict';
const $ = id => id==='lot'?document.getElementById('lot'):root.querySelector('#'+id);
const root = $('lot'), all = JSON.parse($('drawData').textContent);
const numbers = Array.from({length:45},(_,i)=>i+1);
const byRound = new Map(all.map(d=>[d.r,d]));
const money = n=>'₩'+n.toLocaleString('en-US');
const sum = a=>a.reduce((x,y)=>x+y,0);
const shared = (a,b)=>a.filter(n=>b.includes(n)).length;
const digits = s=>s.trim()?s.trim().split(/[\s,]+/).map(Number):[];
const kv = (k,v)=>'<article><small>'+k+'</small><strong>'+v+'</strong></article>';
const colors=['#c78a0b','#347acf','#d95452','#627480','#439351'];
function balls(a,bonus=null,match=null){
  function ball(n){
    const cls=match?(match.includes(n)?'hit':'miss'):'';
    return '<i class="'+cls+'" style="--h:'+colors[Math.floor((n-1)/10)]+'">'+n+'</i>';
  }
  return '<div class="balls">'+a.map(ball).join('')+(bonus?' + '+ball(bonus):'')+'</div>';
}
function stats(a){
  let streak=1,run=1,pairs=0;
  a.slice(1).forEach((n,i)=>{
    if(n===a[i]+1){streak++; pairs++;}else streak=1;
    run=Math.max(run,streak);
  });
  return {odd:a.filter(n=>n%2).length,low:a.filter(n=>n<=22).length,run,pairs,total:sum(a)};
}
function summary(a){
  const s=stats(a);
  return 'Sum '+s.total+' · Odd/even '+s.odd+'/'+(6-s.odd)+' · Low/high '+s.low+'/'+(6-s.low)+' · Adjacent pairs '+s.pairs;
}
function chart(name,obj){
  const max=Math.max(1,...Object.values(obj));
  return '<article><h2>'+name+'</h2>'+Object.entries(obj).map(([k,v])=>
    '<div class="bar"><span>'+k+'</span><i style="width:'+100*v/max+'%"></i>'+v+'</div>').join('')+'</article>';
}
let data=[],freq=[],pairs,focus=1,index=all.length-1;
function draw(){
  const d=all[index];
  $('roundTitle').textContent=d?'Round '+d.r+' · '+d.date:'Add a draw in Settings';
  $('winner').innerHTML=d?balls(d.nums,d.bonus)+'<p>'+summary(d.nums)+'</p>':'';
  $('prevDraw').disabled=index<=0;
  $('nextDraw').disabled=index>=all.length-1;
}
$('prevDraw').onclick=()=>{index--;draw();};
$('nextDraw').onclick=()=>{index++;draw();};
function counts(rows){
  const c=Array(46).fill(0);
  for(const d of rows) for(const n of d.nums)c[n]++;
  return c;
}
function windowSize(){
  return +$('windowSize').value===-1?Math.min(10000,Math.max(1,Math.floor(+$('customWindow').value)||1)):+$('windowSize').value;
}
function analyze(){
  $('customWindow').hidden=$('windowSize').value!=='-1';
  data=all.slice(-windowSize());
  const size=data.length, visits=Array.from({length:46},()=>[]);
  pairs=Array.from({length:46},()=>Array(46).fill(0));
  const bonus=Array(46).fill(0), c=counts(data);
  const old=counts(all.slice(Math.max(0,all.length-2*size),all.length-size));
  const plots={'Odd / even':{},'Low / high (1–22 / 23–45)':{},'Number sums':{},'Consecutive pairs':{},'Repeated from previous round':{},'Number ranges':{},'Draws since last hit':{},'Frequency by number':{}};
  const inc=(key,label)=>plots[key][label]=(plots[key][label]||0)+1;
  data.forEach(({r,nums,bonus:b},i)=>{
    const s=stats(nums);
    if(b)bonus[b]++;
    inc('Odd / even',s.odd+' / '+(6-s.odd));
    inc('Low / high (1–22 / 23–45)',s.low+' / '+(6-s.low));
    const start=Math.floor(s.total/20)*20;
    inc('Number sums',start+'–'+(start+19));
    inc('Consecutive pairs',s.pairs);
    if(byRound.has(r-1))inc('Repeated from previous round',shared(nums,byRound.get(r-1).nums));
    for(const n of nums){
      visits[n].push(i);
      inc('Number ranges',['1–10','11–20','21–30','31–40','41–45'][Math.floor((n-1)/10)]);
      for(const m of nums)if(n!==m)pairs[n][m]++;
    }
  });
  freq=numbers.map(n=>{
    const v=visits[n], gaps=v.slice(1).map((x,j)=>x-v[j]), age=size-1-(v.at(-1)??-1);
    plots['Draws since last hit'][n]=age;
    plots['Frequency by number'][n]=c[n];
    return {n,values:[c[n],age,gaps.length?+(sum(gaps)/gaps.length).toFixed(1):null,
      size && all.length>=2*size?c[n]-old[n]:null,bonus[n]],longest:gaps.length?Math.max(...gaps)-1:null};
  });
  const rank=i=>[...freq].sort((a,b)=>b.values[i]-a.values[i]);
  const top=rank(0)[0], absent=rank(1)[0];
  $('metrics').innerHTML=kv('Stored draws',all.length)+kv('Selected draws',size)+kv('Most frequent',size?'#'+top.n+' · '+top.values[0]+' hits':'—')+kv('Longest current gap',size?'#'+absent.n+' · '+absent.values[1]:'—');
  $('coverage').textContent=size?'Analysis · '+size+' stored draws · #'+data[0].r+' – #'+data.at(-1).r:'No stored draws yet';
  $('charts').innerHTML=Object.entries(plots).map(([k,v])=>chart(k,v)).join('');
  const topPairs=numbers.flatMap(n=>numbers.filter(m=>m>n&&pairs[n][m]).map(m=>[n,m,pairs[n][m]])).sort((a,b)=>b[2]-a[2]);
  $('topPairs').textContent='Top pairs · '+topPairs.slice(0,20).map(([n,m,v])=>n+' + '+m+' ('+v+')').join(' · ');
  $('partner').value=focus;
  renderMap();
  if(picks.length)renderPicks();
  $('comparison').replaceChildren();
}
function renderMap(){
  const i=$('metric').selectedIndex;
  const values=freq.map(f=>f.values[i]);
  const max=Math.max(1,...values.map(Math.abs));
  $('scale').textContent=i===3?'Change in hits from the previous equal window. Blue means fewer hits. A dash means insufficient data.':'Darker cells mean larger values. Select a number for details. Gaps count stored draws only.';
  function cell(n,v,selected){
    const tint=v<0?'207,77%,82%':'167,49%,74%';
    return '<button class="cell '+(selected?'sel':'')+'" data-n="'+n+'" style="background:hsla('+tint+','+(.12+.88*Math.abs(v)/max)+')">'+n+'<span>'+(v??'—')+'</span></button>';
  }
  $('map').innerHTML=numbers.map(n=>cell(n,values[n-1],focus===n)).join('');
  const f=freq[focus-1],v=f.values;
  const partner=numbers.slice().sort((a,b)=>pairs[focus][b]-pairs[focus][a])[0];
  $('detail').textContent='#'+focus+' · '+v[0]+' hits · '+(v[0]?'Last seen '+v[1]+' draws ago':'Absent throughout window')+' · Average interval '+(v[2]??'—')+' · Longest completed gap '+(f.longest??'—')+' · Bonus '+v[4]+' · Top partner '+(v[0]?'#'+partner:'—');
  const peak=Math.max(1,...pairs[focus]);
  $('pairs').innerHTML=numbers.map(n=>'<button class="cell" data-n="'+n+'" style="background:rgba(39,176,160,'+(.1+.55*pairs[focus][n]/peak)+')">'+n+'<span>'+(n===focus?'—':pairs[focus][n])+'</span></button>').join('');
}
$('partner').innerHTML=numbers.map(n=>'<option>'+n+'</option>').join('');
$('partner').onchange=()=>{focus=+$('partner').value;renderMap();};
for(const id of ['pairs','map'])$(id).onclick=e=>{
  const n=e.target.closest('button')?.dataset.n;
  if(n){focus=+n;$('partner').value=n;renderMap();}
};
$('metric').onchange=renderMap;
$('windowSize').onchange=$('customWindow').onchange=analyze;
let page=30;
function archive(){
  const q=$('search').value.trim(),mode=$('mode').value;
  const rows=all.filter(d=>!q||(mode==='Round'?d.r===Number(q):mode==='Date'?d.date.startsWith(q):
    digits(q).every(n=>d.nums.includes(n)||d.bonus===n))).reverse();
  $('found').textContent=rows.length+' results · Number search includes bonus';
  $('archive').innerHTML=rows.slice(0,page).map(d=>'<div class="row2"><strong>#'+d.r+' · '+d.date+'</strong>'+balls(d.nums,d.bonus)+summary(d.nums)+'</div>').join('');
  $('more').hidden=rows.length<=page;
}
$('search').oninput=$('mode').onchange=()=>{page=30;archive();};
$('clear').onclick=()=>{$('search').value='';page=30;archive();};
$('more').onclick=()=>{page+=30;archive();};
const gaps=[];
for(let i=1;i<=(all.at(-1)?.r||0);i++)if(!byRound.has(i))gaps.push(i);
$('gaps').textContent=all.length?'Missing through #'+all.at(-1).r+' · '+(gaps.join(', ')||'None'):'No draws stored.';
function route(){
  const id=location.hash.slice(1);
  const active=['analysis','history','generator','tickets','settings'].includes(id)?id:'overview';
  root.querySelectorAll('section').forEach(s=>s.hidden=s.id!==active&&!(s.id==='heat'&&['overview','analysis'].includes(active)));
  root.querySelectorAll('nav a').forEach(a=>a.classList.toggle('on',a.hash==='#'+active));
  root.scrollIntoView({block:'start'});
}
window.addEventListener('hashchange',route);
const ticket=$('ticketForm'),fields=ticket.elements;
function reset(){
  fields.namedItem('id').value='';
  fields.round.defaultValue=(all.at(-1)?.r||0)+1;
  $('editor').querySelector('h2').textContent='Save a ticket';
}
ticket.onreset=reset;
reset();
function edit(row){
  ticket.reset();
  for(const name of ['numbers','round','purchased','expense','prize','cost'])fields.namedItem(name).value=row[name]||'';
  fields.namedItem('id').value=row.key||'';
  fields.cost.value=+row.cost||1000;
  fields.prize.value=row.prize||0;
  $('editor').querySelector('h2').textContent=row.key?'Edit ticket':'Save a ticket';
  location.hash='tickets';
  setTimeout(()=>$('editor').scrollIntoView({block:'center'}),80);
}
function result(n,bonus){
  return n===6?'1st prize':n===5?(bonus===null?'Bonus missing':bonus?'2nd prize':'3rd prize'):n===4?'4th prize':n===3?'5th prize':'No prize';
}
const month={},year={};
let spent=0,won=0,bought=0;
for(const node of root.querySelectorAll('.ticket')){
  const t=node.dataset,n=digits(t.numbers),d=byRound.get(+t.round);
  let label='Awaiting draw';
  if(d){
    const hits=shared(n,d.nums),b=d.bonus?n.includes(d.bonus):null;
    label=hits+'/6'+(b?' + bonus':'')+' · '+result(hits,b);
  }
  node.querySelector('.match').innerHTML=balls(n,null,d?.nums)+'<p>'+label+'</p>';
  node.querySelector('.edit').onclick=()=>edit(t);
  if(t.purchased){
    const m=t.purchased.slice(0,7),y=m.slice(0,4);
    month[m]=(month[m]||0)+Number(t.cost);
    year[y]=(year[y]||0)+Number(t.prize)-Number(t.cost);
    bought++;spent+=Number(t.cost);won+=Number(t.prize);
  }
}
const current=month[root.dataset.today.slice(0,7)]||0,limit=+root.dataset.budget;
$('totals').innerHTML=kv('Purchased sets',bought)+kv('Spent',money(spent))+kv('Received',money(won))+kv('Net',money(won-spent));
$('monthly').innerHTML='<p class="'+(limit&&current>=limit?'warn':'')+'">This month · '+money(current)+(limit?' / '+money(limit)+(current>=limit?' · Limit reached':''):'')+'</p>'+chart('KRW by purchase month',Object.fromEntries(Object.entries(month).sort()));
$('annual').textContent='Net by purchase year · '+Object.entries(year).map(([y,n])=>y+' '+money(n)).join(' · ');
function sampler(mode,c,include=[],exclude=[]){
  const pool=numbers.filter(n=>!include.includes(n)&&!exclude.includes(n));
  const high=Math.max(1,...c);
  const weight=n=>1+2*c[n]/high;
  return ()=>{
    const a=include.slice(),left=pool.slice();
    while(a.length<6){
      const hot=mode==='Hot'||(mode==='Mixed'&&a.length%2===0);
      const cold=mode==='Cold'||(mode==='Mixed'&&!hot);
      let i=Math.floor(Math.random()*left.length);
      if(hot||cold){
        const weights=left.map(n=>hot?weight(n):4-weight(n));
        let x=Math.random()*sum(weights);
        i=weights.findIndex(w=>(x-=w)<0);
      }
      a.push(left.splice(i,1)[0]);
    }
    a.sort((x,y)=>x-y);
    const f=stats(a);
    return mode==='Balanced'&&(f.odd<2||f.odd>4||f.low<2||f.low>4)?null:a;
  };
}
let picks=[];
const batch=$('saveBatch'), round=batch.elements.round;
const storageKey='lotto.batch.'+root.dataset.owner;
const saved=new Set([...root.querySelectorAll('.ticket')].map(t=>t.dataset.round+':'+t.dataset.numbers));
function remember(){
  try{
    if(picks.length)sessionStorage.setItem(storageKey,JSON.stringify({picks,round:round.value}));
    else sessionStorage.removeItem(storageKey);
  }catch{} // Saving to the server still works with browser storage disabled.
}
function restore(){
  try{
    const draft=JSON.parse(sessionStorage.getItem(storageKey));
    if(!draft || !Array.isArray(draft.picks) || draft.picks.length>10 ||
       !draft.picks.every(a=>Array.isArray(a)&&a.length===6&&new Set(a).size===6&&a.every(n=>numbers.includes(n))))return;
    picks=draft.picks;
    round.value=draft.round;
  }catch{}
}
round.oninput=()=>{remember();renderPicks();};
$('clearBatch').onclick=()=>{picks=[];remember();renderPicks();};
batch.onsubmit=()=>{batch.querySelector('[type=submit]').disabled=true;};

function generate(event,replace=-1){
  event?.preventDefault();
  const include=digits($('inc').value),exclude=digits($('exc').value);
  const valid=a=>a.every(n=>numbers.includes(n))&&new Set(a).size===a.length;
  const count=+$('count').value, mode=$('strategy').value;
  const low=+$('minSum').value,high=+$('maxSum').value,odd=+$('odd').value;
  const overlap=+$('overlap').value,run=+$('run').value;
  const out=$('picks');
  if(!valid(include)||!valid(exclude)||include.length>6||exclude.length>39||shared(include,exclude)||low>high){
    alert('Check number ranges, duplicates, conflicts and sums.');return;
  }
  const c=counts(data),next=sampler(mode,c,include,exclude);
  const kept=replace<0?[]:picks.filter((a,i)=>i!==replace);
  const target=replace<0?count:kept.length+1;
  for(let j=0;j<5000&&kept.length<target;j++){
    const a=next();
    if(!a)continue;
    const s=stats(a);
    if(s.total<low||s.total>high||s.run>run||(odd>=0&&s.odd!==odd)||kept.some(b=>shared(a,b)>overlap))continue;
    kept.push(a);
  }
  if(replace>=0&&kept.length===target)picks[replace]=kept.at(-1);
  else if(replace<0)picks=kept;
  if(replace<0)round.value=(all.at(-1)?.r||0)+1;
  remember();
  renderPicks(kept.length<target);
}
function renderPicks(limited=false){
  const out=$('picks'),c=counts(data);
  batch.hidden=!picks.length;
  batch.querySelectorAll('[name=pick]').forEach(el=>el.remove());
  if(!picks.length&&!limited){out.replaceChildren();return;}
  const isSaved=a=>saved.has(Number(round.value)+':'+a.join(','));
  const pending=picks.filter(a=>!isSaved(a));
  for(const a of pending){
    const field=document.createElement('input');
    field.type='hidden';field.name='pick';field.value=a.join(',');
    batch.append(field);
  }
  const submit=batch.querySelector('[type=submit]');
  submit.disabled=!pending.length;
  submit.textContent=!pending.length?'All saved':(pending.length===picks.length?'Save all':'Save remaining')+' ('+pending.length+')';
  out.innerHTML='<p>'+ (limited?'Search limit reached. Loosen the filters or try again. ':'')+picks.length+' unique sets · Similarity is average hit frequency relative to the most frequent number.</p>'+
    picks.map((a,i)=>{
      const similarity=data.length?Math.round(100*sum(a.map(n=>c[n]))/(6*Math.max(1,...c)))+'%':'—';
      const together=sum(a.flatMap(n=>a.filter(m=>m>n).map(m=>pairs[n][m])));
      return '<div class="row2" data-i="'+i+'"><strong>Set '+(i+1)+'</strong>'+balls(a)+'<details><summary>Analyze · Historical similarity '+similarity+'</summary>'+summary(a)+' · Pair occurrences '+together+'</details>'+(isSaved(a)?'<button disabled>Saved</button>':'<button>Save ticket</button>')+' <button class="light">Copy</button> <button class="light">Regenerate</button></div>';
    }).join('');
}
$('generate').onsubmit=generate;

$('strategy').onchange=()=>{$('rules').open=$('strategy').value==='Custom';};
$('picks').onclick=async e=>{
  const btn=e.target.closest('button');
  if(!btn)return;
  const i=+btn.parentElement.dataset.i,a=picks[i].join(', ');
  if(btn.textContent==='Save ticket'){if(round.reportValidity())edit({numbers:a,round:round.value});}
  else if(btn.textContent==='Regenerate')generate(null,i);
  else try{await navigator.clipboard.writeText(a);btn.textContent='Copied';}catch{prompt('Copy numbers',a);}
};
$('test').onclick=async()=>{
  const limit=+$('testSize').value,window=windowSize(),out=$('comparison');
  const start=Math.max(10,limit?all.length-limit:10);
  if(start>=all.length){out.textContent='At least 11 stored draws required.';return;}
  const modes=['Random','Balanced','Hot','Cold','Mixed'];
  const results=modes.map(()=>Array(7).fill(0));
  $('test').disabled=$('windowSize').disabled=$('customWindow').disabled=$('testSize').disabled=true;
  try{
    for(let i=start;i<all.length;i++){
      const c=counts(all.slice(window?Math.max(0,i-window):0,i));
      modes.forEach((mode,j)=>{
        const next=sampler(mode,c);
        for(let k=0;k<5;k++){
          let a;do{a=next();}while(!a);
          results[j][shared(a,all[i].nums)]++;
        }
      });
      if(i%50===0){out.textContent='Testing round '+all[i].r;await new Promise(resolve=>setTimeout(resolve,0));}
    }
    out.innerHTML='<p>'+((all.length-start)*5)+' sets per strategy · Main numbers matched. Results vary with each simulation and do not predict future draws.</p><div class="scroll"><table><tr><th>Strategy</th>'+results[0].map((_,i)=>'<th>'+i+'/6</th>').join('')+'</tr>'+results.map((a,j)=>'<tr><td>'+modes[j]+'</td>'+a.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')+'</table></div>';
  }finally{$('test').disabled=$('windowSize').disabled=$('customWindow').disabled=$('testSize').disabled=false;}
};
draw();analyze();archive();restore();renderPicks();route();
})();
