// Ekrany Faktury, Statystyki i Więcej.
const MEDIA={prad:'Prąd',gaz:'Gaz',woda:'Woda'},NAMES={...MEDIA,paliwo:'Paliwo'};
const TITLES={bills:'Faktury',bill:'Faktura',add:'Dodaj',stats:'Statystyki',more:'Więcej',subs:'Subskrypcje',periodic:'Koszty roczne',import:'Import i przeliczanie',account:'Konto',loans:'Kredyty',piggy:'Skarbonka',fuel:'Paliwo',budget:'Limity',loan:'Nadpłaty',meter:'Licznik prądu',heat:'Gaz z ogrzewania',settings:'Ustawienia'};
let page={name:'bills'}, data=null, msg=null, charts=[];
const ui={filter:'',year:'',limit:40,tab:'',period:'',addTab:'pdf',hint:'prad',result:null,busy:false,edit:null,lump:'',monthly:''};

const pageTitle=()=>page.name==='breakdown'?(data?data.name:''):page.name==='account'&&data?(data.fund?data.name:'Konto '+data.name):TITLES[page.name];
const option=(v,label,sel)=>`<option value="${esc(v)}"${String(v)===String(sel??'')?' selected':''}>${esc(label)}</option>`;
const select=(label,name,opts,sel,extra='')=>`<label>${label}<select name="${name}" ${extra}>${opts.map(o=>option(o[0],o[1],sel)).join('')}</select></label>`;
const field=(label,name,value,type='text',extra='')=>`<label>${label}<input name="${name}" type="${type==='num'?'text':type}" ${type==='num'?'inputmode="decimal"':''} value="${esc(value??'')}" ${extra}></label>`;
const form=(action,title,body,button='Zapisz')=>`<form class="card" data-action="${action}">${title?`<h3>${title}</h3>`:''}${body}<button class="btn" style="margin:0">${button}</button></form>`;
const chips=(attr,list,on)=>`<div class="chips">${list.map(o=>`<button data-${attr}="${esc(o[0])}" class="${o[0]===on?'on':''}">${esc(o[1])}</button>`).join('')}</div>`;
const back=(to,label)=>`<button class="btn ghost" data-open="${to}">‹ ${label}</button>`;
const menu=(open,icon,name,info)=>`<button class="row" data-open="${open}">${dot(icon)}<div class="mid">${name}<br><small>${info}</small></div><span class="muted">›</span></button>`;

// ---------- wczytywanie i nawigacja ----------
function openTab(v){open_(v==='bills'?'bills':v==='stats'?'stats':'more')}
function open_(name,extra={}){
  if(name==='partial'){ui.filter='partial';ui.year='';name='bills'}
  page={name,...extra};data=null;msg=null;ui.edit=null;ui.result=null;
  view=['bills','bill','add'].includes(name)?'bills':name==='stats'?'stats':name==='account'||name==='breakdown'||name==='piggy'||name==='budget'||name==='fuel'?'account':'more';
  render();scrollTo(0,0);loadPage();
}
function url(){
  const p=page.name;
  if(p==='loan') return `api/loan?id=${page.id}&lump=${encodeURIComponent(ui.lump)}&monthly=${encodeURIComponent(ui.monthly)}`;
  if(p==='stats') return `api/stats?tab=${ui.tab}&period=${encodeURIComponent(ui.period)}`;
  if(p==='account') return 'api/account?id='+page.id;
  if(p==='breakdown') return 'api/breakdown?id='+page.id;
  if(p==='bill') return 'api/bill?id='+page.id;
  if(p==='more') return 'api/start';
  return 'api/'+p;
}
async function loadPage(){
  const mine=++asked,u=url();
  try{
    const r=await fetch(u),j=await r.json();
    if(!r.ok) throw new Error(j.error);
    if(mine!==asked) return;
    data=j;render();
  }catch(e){if(mine===asked) main.textContent=e.message||'Nie udało się wczytać danych.'}
}
function say(text,bad){msg={text,bad};const el=$('#msg');if(el){el.className=bad?'err':'ok';el.textContent=text;el.scrollIntoView({block:'nearest'})}}
async function post(u,body,headers={'Content-Type':'application/json'}){
  const r=await fetch(u,{method:'POST',headers,body});
  const j=await r.json().catch(()=>({}));
  if(!r.ok) throw new Error(j.error||'Nie udało się zapisać.');
  return j;
}

// ---------- wykresy i klocki ----------
const fmtv=(v,d)=>v==null?'–':v.toLocaleString('pl-PL',{maximumFractionDigits:d});
function drawChart(b){
  const W=360,H=170,L=40,B=18,T=8,n=b.x.length,bars=b.t==='bars';
  const stack=bars?b.x.map((_,i)=>b.series.reduce((a,s)=>a+Math.max(0,s.values[i]||0),0)):b.series.flatMap(s=>s.values.filter(v=>v!=null));
  let max=Math.max(...stack,0),min=bars?0:Math.min(...stack,max);
  if(!bars&&min>0&&min>max*.5) min*=.9; else if(min>0) min=0;
  if(max===min) max=min+1;
  const y=v=>T+(H-B-T)*(1-(v-min)/(max-min)), step=(W-L)/n, x=i=>L+step*(i+.5);
  const dec=max-min<5?2:0;
  let s=[min,(min+max)/2,max].map(v=>`<line x1="${L}" x2="${W}" y1="${y(v)}" y2="${y(v)}" stroke="var(--line)"/><text x="${L-4}" y="${y(v)+4}" text-anchor="end">${fmtv(v,dec)}</text>`).join('');
  const every=Math.ceil(n/6);
  b.x.forEach((l,i)=>{if((n-1-i)%every===0) s+=`<text x="${x(i)}" y="${H-4}" text-anchor="${i===n-1?'end':'middle'}">${esc(l)}</text>`});
  if(bars) b.x.forEach((_,i)=>{let sum=0;b.series.forEach(se=>{const v=Math.max(0,se.values[i]||0);if(v) s+=`<rect x="${x(i)-step*.35}" y="${y(sum+v)}" width="${step*.7}" height="${y(sum)-y(sum+v)}" fill="${se.color}" stroke="none"/>`;sum+=v})});
  else b.series.forEach(se=>{const pts=se.values.map((v,i)=>v==null?null:[x(i),y(v)]).filter(Boolean);
    s+=`<polyline points="${pts.join(' ')}" fill="none" style="stroke:${se.color};stroke-width:2"/>`;
    if(pts.length<20) s+=pts.map(p=>`<circle cx="${p[0]}" cy="${p[1]}" r="2.5" fill="${se.color}" stroke="none"/>`).join('')});
  const id=charts.push(b)-1;
  return `<div class="card"><h3>${esc(b.title)}</h3><svg class="chart" data-chart="${id}" viewBox="0 0 ${W} ${H}">${s}</svg><div class="readout muted" id="read${id}">Dotknij wykresu, aby zobaczyć wartości.</div>${b.series.length>1?`<div class="legend">${b.series.map(se=>`<span><i style="background:${se.color}"></i>${esc(se.name)}</span>`).join('')}</div>`:''}${b.note?`<small>${esc(b.note)}</small>`:''}</div>`;
}
document.addEventListener('pointerdown',ev=>{
  const svg=ev.target.closest('[data-chart]');
  if(!svg) return;
  const id=+svg.dataset.chart,b=charts[id],r=svg.getBoundingClientRect(),px=(ev.clientX-r.left)/r.width*360;
  const i=Math.max(0,Math.min(b.x.length-1,Math.floor((px-40)/(320/b.x.length))));
  $('#read'+id).textContent=b.x[i]+': '+b.series.filter(s=>s.values[i]!=null).map(s=>(b.series.length>1?s.name+' ':'')+fmtv(s.values[i],b.dec||0)).join(' · ');
});
function block(b){
  if(b.t==='tiles') return `<div class="grid">${b.items.map(i=>`<div class="card"><small>${esc(i.label)}</small><div class="big">${esc(i.value)}</div><small>${esc(i.sub)}</small></div>`).join('')}</div>`;
  if(b.t==='note') return `<p class="muted" style="margin:0 4px 10px${b.kind==='good'?';color:var(--good)':b.kind==='bad'?';color:var(--bad)':''}">${esc(b.text)}</p>`;
  if(b.t==='table') return `<div class="card"><h3>${esc(b.title)}</h3><div class="scroll"><table><tr>${b.cols.map(c=>`<th>${esc(c)}</th>`).join('')}</tr>${b.rows.map(r=>`<tr>${r.map(c=>`<td>${esc(c)}</td>`).join('')}</tr>`).join('')}</table></div>${b.note?`<small>${esc(b.note)}</small>`:''}</div>`;
  return drawChart(b);
}

// ---------- faktury ----------
function billsView(){
  const all=data.bills,years=[...new Set(all.map(b=>b.date?.slice(0,4)).filter(Boolean))];
  const list=all.filter(b=>(!ui.filter||(ui.filter==='partial'?b.partial:b.utility===ui.filter))&&(!ui.year||b.date?.startsWith(ui.year)));
  let h='<button class="btn" data-open="add">Dodaj fakturę</button>';
  const filters=[['','Wszystkie'],...Object.entries(NAMES)];
  if(all.some(b=>b.partial)) filters.push(['partial','Niepełne']);
  h+=chips('filter',filters,ui.filter)+select('Rok','year',[['','Wszystkie'],...years.map(y=>[y,y])],ui.year,'data-change="year"');
  h+=`<div class="card">${list.slice(0,ui.limit).map(b=>`<button class="row" data-bill="${b.id}">${dot(b.utility)}<div class="mid">${esc(b.number||b.note||b.provider)}<br><small>${b.date?day(b.date)+' '+b.date.slice(0,4):'bez daty'}${b.pdf?' · PDF':''}</small>${b.partial?' <span class="tag">niepełne dane</span>':''}</div><div class="end">${b.amount==null?'brak kwoty':exact(b.amount)}</div></button>`).join('')||'<small>Brak faktur.</small>'}</div>`;
  if(list.length>ui.limit) h+=`<button class="btn ghost" data-more="1">Pokaż więcej (${list.length-ui.limit})</button>`;
  return h;
}
function billFields(b){
  return select('Rodzaj','utility',Object.entries(b.utility==='paliwo'?NAMES:MEDIA),b.utility)+field('Kwota brutto (zł)','amount_gross',b.amount_gross,'num')+
    field('Data wystawienia','issue_date',b.issue_date,'date')+field('Numer faktury','invoice_no',b.invoice_no)+
    field('Okres od','period_start',b.period_start,'date')+field('Okres do','period_end',b.period_end,'date')+
    field('Zużycie','consumption',b.consumption,'num')+select('Jednostka','unit',[['',' – '],['kWh','kWh'],['m3','m³'],['l','l']],b.unit)+
    field('Dostawca (puste = domyślny)','provider',b.provider)+field('Notatka','note',b.note);
}
function billView(){
  const b=data.bill;
  const pdf=data.pdf?`<a class="btn" href="api/pdf?id=${b.id}" download>Pobierz PDF</a>`:`<div class="card"><label style="margin:0">Dołącz PDF<input type="file" accept="application/pdf" data-attach="${b.id}"></label></div>`;
  return back('bills','Lista faktur')+pdf+form('bill-save','',`<input type="hidden" name="id" value="${b.id}">`+billFields(b))+
    `<button class="btn ghost" data-delbill="${b.id}" style="color:var(--bad)">Usuń fakturę</button>`;
}
function resultTable(rows){
  return `<div class="card"><h3>Wynik</h3>${rows.map(r=>`<div class="row"><div class="mid">${esc(r.Numer||r.Plik)}<br><small>${esc([r.Dostawca,r.Kwota&&r.Kwota+' zł',r['Okres']].filter(Boolean).join(' · '))}</small><br><span class="tag">${esc(r.Wynik)}</span></div></div>`).join('')||'<small>Brak faktur z PDF.</small>'}</div>`;
}
function addView(){
  let h=back('bills','Lista faktur')+chips('addtab',[['pdf','Faktura PDF'],['manual','Ręcznie']],ui.addTab);
  if(ui.addTab==='manual') return h+form('bill-add','',billFields({utility:'prad',issue_date:data.today}),'Dodaj fakturę');
  if(data.waiting.length) h+=`<div class="card accent"><h3>Czekają na PDF</h3>${data.waiting.map(esc).join('<br>')}<br><small>Wgraj te pliki, dopasują się po numerze.</small></div>`;
  h+=`<div class="card">${select('Rodzaj, jeśli dostawca nie zostanie rozpoznany','hint',Object.entries(MEDIA),ui.hint,'data-change="hint"')}<label style="margin:0">Pliki PDF (można kilka)<input type="file" accept="application/pdf" multiple data-upload="1"></label></div>`;
  if(ui.busy) h+='<p class="muted">Przetwarzam…</p>';
  if(ui.result) h+=resultTable(ui.result);
  return h;
}

// ---------- statystyki ----------
function statsView(){
  let h=chips('tab',[['','Ogólne'],['prad','Prąd'],['gaz','Gaz'],['woda','Woda'],['fuel','Paliwo']],ui.tab);
  if(data.periods) h+=select('Okres','period',data.periods,data.period,'data-change="period"');
  return h+data.blocks.map(block).join('');
}

// ---------- więcej ----------
function moreView(){
  return `<div class="card">${menu('subs','sub','Subskrypcje','Spotify, telefon, internet')}${menu('periodic','per','Koszty roczne','OC, przeglądy, ubezpieczenia')}${menu('loans','loan','Kredyty','raty i kwota do spłaty')}${menu('import','man','Import i przeliczanie','historia paliwa, CSV, odczyt PDF')}${menu('meter','prad','Licznik prądu','sensor z HA, odczyty, kalibracja')}${menu('heat','gaz','Gaz z ogrzewania','koszt gazu wg czasu grzania pokoi')}${menu('settings','home','Ustawienia','zaległości, skarbonka')}</div>
  <small>Wersja ${esc(data.version)}</small>`;
}
function subForm(category,item){
  const i=item||{cycle:category==='sub'?'month':'year',active:true};
  return form('sub-save',item?'Edycja':category==='sub'?'Nowa subskrypcja':'Nowy koszt',
    `<input type="hidden" name="category" value="${category}"><input type="hidden" name="id" value="${i.id??''}">`+
    field('Nazwa','name',i.name,'text','required maxlength="80"')+field('Kwota jednej płatności (zł)','amount',i.amount,'num','required')+
    select('Jak często','cycle',Object.entries(data.cycles),i.cycle)+field(category==='sub'?'Data jednej z płatności':'Najbliższy termin','next_date',i.next_date,'date')+
    field('Notatka','note',i.note)+`<label class="check"><input type="checkbox" name="active" ${i.active?'checked':''}> Aktywna (liczona w sumach)</label>`)+
    (item?`<button class="btn ghost" data-delsub="${item.id}" style="color:var(--bad)">Usuń</button>`:'')+'<button class="btn ghost" data-edit="">Anuluj</button>';
}
function subsView(category){
  let h=back('more','Więcej');
  if(ui.edit!==null) return h+subForm(category,data.items.find(i=>i.id===+ui.edit));
  h+=data.head.map(block).join('');
  h+=`<div class="card">${data.items.map(i=>`<button class="row ${i.active?'':'off'}" data-edit="${i.id}">${dot(category==='sub'?'sub':'per')}<div class="mid">${esc(i.name)}<br><small>${esc(i.cycle_name)}${i.due?' · '+day(i.due)+' '+i.due.slice(0,4):''}${i.active?'':' · wstrzymana'}</small></div><div class="end">${exact(i.amount)}</div></button>`).join('')||'<small>Jeszcze nic tu nie ma.</small>'}</div>`;
  h+=`<button class="btn" data-edit="new">Dodaj ${category==='sub'?'subskrypcję':'koszt'}</button>`;
  h+=data.blocks.map(block).join('');
  if(category==='periodic') h+=form('periodic-settings','Ustawienia planu',field('Odłożono na koszty roczne (zł)','pool',data.pool,'num')+field('Minimalny zapas (zł)','buffer',data.buffer,'num')+select('Planuj na','horizon',[6,12,18,24,36].map(n=>[n,n+' miesięcy']),data.horizon));
  return h;
}
function importView(){
  let h=back('more','Więcej')+`<div class="card"><h3>Historia paliwa z Drivvo</h3><small>Tylko poglądowe wydatki z poprzednich lat, nie trafia do Tankowań.</small>${data.history.map(x=>`<p style="margin-top:8px">${esc(x)}</p>`).join('')}<input type="file" accept=".csv,text/csv" data-drivvo="1">${data.history.length?'<button class="btn ghost" data-delhistory="1" style="margin:10px 0 0;color:var(--bad)">Usuń historię</button>':''}<p class="muted" style="margin-top:8px">${data.tankowania===null?'Nie widzę danych z aplikacji Tankowania.':'Z Tankowań odczytano wpisów: '+data.tankowania}</p></div><div class="card"><h3>Import faktur z CSV</h3><small>Kolumny: utility (prad/gaz/woda), provider, invoice_no, issue_date, period_start, period_end, amount_gross, consumption, unit. Daty RRRR-MM-DD.</small><input type="file" accept=".csv,text/csv" data-csv="1"></div>`;
  h+=form('reparse','Przelicz faktury z zapisanych PDF',select('Które','utility',[['','Wszystkie'],...Object.entries(MEDIA)],'')+'<p class="muted" style="margin-bottom:10px">Odtwarza kwoty, okresy, pozycje i stan konta. Może potrwać.</p>','Przelicz');
  if(ui.busy) h+='<p class="muted">Przeliczam…</p>';
  if(ui.result) h+=resultTable(ui.result);
  return h;
}
function settingsView(){
  return back('more','Więcej')+form('settings','',select('Zaległości licz od miesiąca','track_start',data.months.map(m=>[m,monthName(m)]),data.track_start)+
    '');
}

function accountView(){
  const s=data.state;
  let h=`<button class="btn ghost" data-v="start">‹ Start</button>`;
  const f=data.fund;
  if(f) h+=`<div class="card ${f.balance>=f.target?'done':'alert'}"><h3>Odłożone</h3><div class="big">${exact(f.balance)}</div><small>powinno być dziś ${exact(f.target)} · rata ${exact(f.monthly)} miesięcznie</small></div>`;
  if(s) h+=`<div class="card ${s.balance>=0?'done':'alert'}"><h3>${s.balance>=0?'Nadpłata':'Zaległość'}</h3><div class="big">${exact(Math.abs(s.balance))}</div></div>`;
  h+=form('deposit-add','Nowa wpłata',`<input type="hidden" name="utility" value="${data.utility}">`+field('Kwota (zł)','amount',data.last_amount,'num','required')+field('Data','date',data.today,'date','required'),'Dodaj wpłatę');
  h+=data.blocks.map(block).join('');
  if(f) h+=form('fund-set','Popraw stan',field('Ile jest odłożone teraz (zł)','amount',Math.round(f.balance*100)/100,'num','required'));
  h+=form('deposit-rule','Wpłacam co miesiąc',`<input type="hidden" name="utility" value="${data.utility}">`+field('Kwota (zł), puste = wyłączone','amount',data.rule.amount,'num')+field('Dzień miesiąca','day',data.rule.day,'num')+field('Licz od dnia','from',data.rule.from,'date')+'<p class="muted" style="margin-bottom:10px">Takie wpłaty doliczają się same, nie dodawaj ich drugi raz ręcznie.</p>');
  if(data.deposits.length) h+=`<div class="card"><h3>Wpłaty</h3>${data.deposits.map(d=>`<div class="row"><div class="mid">${day(d.date)} ${d.date.slice(0,4)}<br><small>${d.id?'dodana ręcznie':'co miesiąc'}</small></div><div class="end">${exact(d.amount)}</div>${d.id?`<button class="tick" data-deldep="${d.id}" aria-label="Usuń" style="color:var(--bad);background:none">✕</button>`:'<span style="width:30px"></span>'}</div>`).join('')}</div>`;
  return h;
}
function breakdownView(){
  let h=`<button class="btn ghost" data-v="start">‹ Start</button><div class="card accent"><h3>Razem miesięcznie</h3><div class="big">${exact(data.total)}</div></div>`;
  return h+(data.groups.map(g=>`<div class="card"><h3>${esc(g.title)} · ${exact(g.total)}</h3>${g.items.map(i=>row(i.type,i.name,i.info,exact(i.amount))).join('')}</div>`).join('')||'<div class="card"><small>Jeszcze nic tu nie ma.</small></div>');
}
function piggyView(){
  let h=`<button class="btn ghost" data-v="start">‹ Start</button>`;
  const missing=data.target-data.balance;
  if(data.amount) h+=`<div class="card ${missing>0.5?'alert':'done'}"><h3>Jest w skarbonce</h3><div class="big">${exact(data.balance)}</div><small>powinno być ${exact(data.target)} · ${missing>0.5?'brakuje '+exact(missing):missing<-0.5?'nadwyżka '+exact(-missing):'wszystko się zgadza'}</small></div>`;
  if(data.amount){
    h+=form('piggy-op','Wypłata, zwrot, wydatek',select('Co robisz','kind',[['out','Wypłacam i oddam'],['back','Oddaję / dopłacam'],['spend','Wydane na cel (nie oddaję)']],'out')+field('Kwota (zł)','amount','','num','required')+field('Data','date',data.today,'date')+field('Notatka','note','','text','maxlength="80"'));
    h+=form('piggy-op','Obecny stan',`<input type="hidden" name="kind" value="set">`+field('Ile faktycznie jest teraz (zł)','amount',Math.round(data.balance*100)/100,'num','required'),'Ustaw stan');
  }
  h+=data.blocks.map(block).join('');
  if(data.history.length) h+=`<div class="card"><h3>Historia</h3>${data.history.map(o=>`<div class="row"><div class="mid">${exact(o.amount)}<br><small>${day(o.date)} ${o.date.slice(0,4)} · ${esc(o.label)}</small></div><button class="btn ghost" data-delop="${o.id}" style="width:auto;margin:0">Usuń</button></div>`).join('')}</div>`;
  return h+form('piggy-save','Ustawienia skarbonki',field('Kwota co miesiąc (zł), puste = wyłączona','amount',data.amount,'num')+field('Dzień miesiąca','day',data.day,'num')+field('Liczona od','from',data.from,'date'));
}
function fuelView(){
  let h=`<button class="btn ghost" data-v="start">‹ Start</button>`;
  if(data.plan) h+=`<div class="card ${data.enough===false?'alert':'done'}"><h3>${data.left>=0?'Do wydania z '+zl(data.available):'Przekroczone ('+zl(data.available)+' dostępne)'}</h3><div class="big">${exact(Math.abs(data.left))}</div><small>${esc(data.text)}${data.missing>0.5?' · do końca miesiąca zabraknie ok. '+zl(data.missing):''}</small></div>`;
  if(data.plan) h+=form('fuel-extra-add','Dodaj wydatek z tej kwoty',field('Kwota (zł)','amount','','num','required')+field('Data','date',data.today,'date')+field('Na co','note','','text','maxlength="80"'),'Dodaj wydatek');
  if(data.extras.length) h+=`<div class="card"><h3>Własne wydatki</h3>${data.extras.map(e=>`<div class="row"><div class="mid">${exact(e.amount)}<br><small>${day(e.date)} ${e.date.slice(0,4)} · ${esc(e.note)}</small></div><button class="btn ghost" data-delfuel="${e.id}" style="width:auto;margin:0">Usuń</button></div>`).join('')}</div>`;
  return h+data.blocks.map(block).join('')+`<button class="btn ghost" data-open="budget">${data.plan?'Zmień limit':'Ustaw limit na paliwo'}</button>`;
}
function budgetView(){
  const v=data.values;
  const phones=[['','bez powiadomień'],...data.services.map(s=>[s,s.replace('mobile_app_','')])];
  if(data.notify&&!data.services.includes(data.notify)) phones.push([data.notify,data.notify.replace('mobile_app_','')]);
  let h=`<button class="btn ghost" data-v="start">‹ Start</button>`+data.blocks.map(block).join('');
  const amount=(label,u)=>field(label+(data.hints[u]?` (puste = wpłata ${data.hints[u]} zł)`:''),u,v[u],'num');
  h+=form('budget-save','Deklaruję co miesiąc (zł)',amount('Prąd','prad')+amount('Gaz','gaz')+amount('Woda','woda')+amount('Paliwo','paliwo')+field('Ostrzegaj o wzroście rok do roku od (%)','yoy',data.yoy,'num')+select('Telefon do powiadomień','notify',phones,data.notify));
  return h+form('budget-test','','','Wyślij powiadomienie testowe');
}
function heatView(){
  return back('more','Więcej')+data.blocks.map(block).join('');
}
function meterView(){
  let h=back('more','Więcej')+data.blocks.map(block).join('');
  h+=form('reading-add','Odczyt licznika zewnętrznego',field('Data odczytu','date',data.today,'date','required')+field('Stan licznika (kWh)','kwh','','num','required')+'<p class="muted" style="margin-bottom:10px">Z faktury albo spisany z licznika. Potrzebne są co najmniej dwa, najlepiej w odstępie kilku tygodni.</p>','Dodaj odczyt');
  if(data.readings.length) h+=`<div class="card"><h3>Odczyty</h3>${data.readings.map(r=>`<div class="row"><div class="mid">${day(r.date)} ${r.date.slice(0,4)}</div><div class="end">${r.kwh.toLocaleString('pl-PL')} kWh</div><button class="tick" data-delread="${r.id}" aria-label="Usuń" style="color:var(--bad);background:none">✕</button></div>`).join('')}</div>`;
  return h+form('meter-sensor','Sensor w Home Assistant',field('Encja z całkowitym zużyciem','sensor',data.sensor,'text','required'));
}

function loanForm(item){
  const i=item||{kind:ui.loanKind||'fixed'};
  let h=item?'':chips('loankind',[['fixed','Stała rata'],['interest','Z odsetkami']],i.kind);
  let body=`<input type="hidden" name="kind" value="${i.kind}"><input type="hidden" name="id" value="${i.id??''}">`+field('Nazwa','name',i.name,'text','required maxlength="80"')+
    field(i.kind==='fixed'?'Rata miesięczna (zł)':'Następna rata (zł)','installment',i.installment,'num','required');
  if(i.kind==='fixed') body+=field('Dzień spłaty w miesiącu (1–31)','day',i.day,'num','required')+field('Data ostatniej raty (liczy się miesiąc i rok)','end_date',i.end_date,'date','required')+field('Kwota do spłaty (puste = rata × liczba rat)','remaining',i.remaining,'num');
  else body+=field('Stan z banku na dzień (puste = dziś)','as_of','','date')+field('Data następnej spłaty','next_date',i.next_date,'date','required')+field('Pozostały kapitał (zł)','capital',i.capital,'num','required')+
    field('Odsetki naliczone w tym miesiącu (zł)','interest',i.interest,'num')+field('Oprocentowanie roczne (%)','rate',i.rate,'num','required')+
    field('RRSO (%), informacyjnie','rrso',i.rrso,'num')+field('Pozostało rat','count',i.count,'num','required');
  h+=form('loan-save',item?'Aktualizacja stanu z banku':'Nowy kredyt',body);
  if(item) h+=`<button class="btn ghost" data-delloan="${item.id}" style="color:var(--bad)">Usuń kredyt</button>`;
  return h+'<button class="btn ghost" data-edit="">Anuluj</button>';
}
function loansView(){
  let h=back('more','Więcej');
  if(ui.edit!==null) return h+loanForm(data.loans.find(x=>x.id===+ui.edit));
  if(data.loans.length) h+=block({t:'tiles',items:[{label:'Do spłaty dziś',value:zl(data.total),sub:''},{label:'Raty miesięcznie',value:zl(data.monthly),sub:''}]});
  h+=data.loans.map(x=>`<div class="card"><div class="row" style="border:0;padding-top:0">${dot('loan')}<div class="mid">${esc(x.name)}<br><small>do spłaty dziś</small></div></div><div class="big" style="margin:4px 0 10px">${exact(x.balance)}</div><table>${x.rows.map(r=>`<tr><td>${esc(r[0])}</td><td>${esc(r[1])}</td></tr>`).join('')}</table>${x.kind==='interest'?`<button class="btn" data-loan="${x.id}" style="margin:10px 0 0">Wpłaty i kalkulator</button>`:''}<button class="btn ghost" data-edit="${x.id}" style="margin:10px 0 0">Edytuj</button></div>`).join('');
  return h+'<button class="btn" data-edit="new">Dodaj kredyt</button>';
}

function loanView(){
  let h=back('loans','Kredyty')+`<div class="card"><h3>${esc(data.name)}</h3><div class="big">${exact(data.balance)}</div><small>kapitał ${exact(data.capital)} + odsetki ${exact(data.interest)}</small></div>`;
  h+=`<form class="card" id="calc"><h3>Kalkulator nadpłat</h3>`+field('Nadpłata jednorazowa dziś (zł)','lump',data.lump,'num')+field('Albo co miesiąc łącznie z ratą (zł)','monthly',data.monthly,'num')+'<button class="btn">Policz</button></form>';
  h+=data.blocks.map(block).join('');
  h+=form('loan-payment-add','Zapisz wpłatę',`<input type="hidden" name="id" value="${data.id}">`+field('Data','date',data.today,'date','required')+field('Kwota (zł)','amount','','num','required')+
    select('Rodzaj','type',[['installment','Nadpłata: niższa rata'],['term','Nadpłata: krótszy okres'],['rata','Rata (zamiast planowej)']],data.effect));
  if(data.payments.length) h+=`<div class="card"><h3>Zapisane wpłaty</h3>`+data.payments.map(p=>`<div class="row"><div class="mid">${exact(p.amount)}<br><small>${day(p.date)} ${p.date.slice(0,4)} · ${esc(p.label)}${p.counted?'':' · w stanie z banku'}</small></div><button class="btn ghost" data-delpay="${p.id}" style="width:auto;margin:0">Usuń</button></div>`).join('')+'</div>';
  return h;
}
document.addEventListener('submit',ev=>{
  if(ev.target.id!=='calc') return;
  ev.preventDefault();
  ui.lump=ev.target.lump.value;ui.monthly=ev.target.monthly.value;msg=null;loadPage();
});

function renderPage(){
  charts=[];
  if(!data){main.textContent='Wczytuję…';return}
  const p=page.name;
  const html=p==='bills'?billsView():p==='bill'?billView():p==='add'?addView():p==='stats'?statsView():p==='more'?moreView():
    p==='subs'?subsView('sub'):p==='periodic'?subsView('periodic'):p==='import'?importView():p==='account'?accountView():p==='loans'?loansView():p==='piggy'?piggyView():p==='budget'?budgetView():p==='fuel'?fuelView():p==='breakdown'?breakdownView():p==='loan'?loanView():p==='meter'?meterView():p==='heat'?heatView():settingsView();
  main.innerHTML=`<div id="msg" class="${msg?.bad?'err':'ok'}">${esc(msg?.text||'')}</div>`+html;
}

// ---------- zdarzenia ----------
function pageClick(b,d){
  if(d.open) open_(d.open);
  else if(d.break) open_('breakdown',{id:d.break});
  else if(d.account) open_('account',{id:d.account});
  else if(d.loan){ui.lump='';ui.monthly='';open_('loan',{id:d.loan})}
  else if(d.delfuel){
    if(!d.sure){d.sure=1;b.textContent='Na pewno?';return true}
    post('api/fuel-extra-delete',JSON.stringify({id:d.delfuel})).then(j=>{msg={text:j.message};loadPage()}).catch(e=>say(e.message,true));
  }
  else if(d.delop){
    if(!d.sure){d.sure=1;b.textContent='Na pewno?';return true}
    post('api/piggy-delete',JSON.stringify({id:d.delop})).then(j=>{msg={text:j.message};loadPage()}).catch(e=>say(e.message,true));
  }
  else if(d.delpay){
    if(!d.sure){d.sure=1;b.textContent='Na pewno?';return true}
    post('api/loan-payment-delete',JSON.stringify({id:d.delpay})).then(j=>{msg={text:j.message};loadPage()}).catch(e=>say(e.message,true));
  }
  else if(d.loankind){ui.loanKind=d.loankind;render()}
  else if(d.delloan){
    if(!d.sure){d.sure=1;b.textContent='Kliknij ponownie, aby usunąć';return true}
    post('api/loan-delete',JSON.stringify({id:d.delloan})).then(j=>{msg={text:j.message};ui.edit=null;loadPage()}).catch(e=>say(e.message,true));
  }
  else if(d.deldep||d.delread){
    if(!d.sure){d.sure=1;b.textContent='?';return true}
    post(d.deldep?'api/deposit-delete':'api/reading-delete',JSON.stringify({id:d.deldep||d.delread})).then(j=>{msg={text:j.message};loadPage()}).catch(e=>say(e.message,true));
  }
  else if(d.bill) open_('bill',{id:+d.bill});
  else if('filter' in d){ui.filter=d.filter;ui.limit=40;render()}
  else if(d.more){ui.limit+=40;render()}
  else if('addtab' in d){ui.addTab=d.addtab;ui.result=null;msg=null;render()}
  else if('tab' in d){ui.tab=d.tab;ui.period='';data=null;render();loadPage()}
  else if('edit' in d){ui.edit=d.edit===''?null:d.edit;msg=null;render();scrollTo(0,0)}
  else if(d.delhistory){
    if(!d.sure){d.sure=1;b.textContent='Kliknij ponownie, aby usunąć';return true}
    post('api/history-delete','{}').then(j=>{msg={text:j.message};loadPage()}).catch(e=>say(e.message,true));
  }
  else if(d.delbill||d.delsub){
    if(!d.sure){d.sure=1;b.textContent='Kliknij ponownie, aby usunąć';return true}
    post(d.delbill?'api/bill-delete':'api/sub-delete',JSON.stringify({id:d.delbill||d.delsub})).then(j=>{
      if(d.delbill) open_('bills');else{ui.edit=null;loadPage()}
      msg={text:j.message};
    }).catch(e=>say(e.message,true));
  }
  else return false;
  return true;
}
document.addEventListener('submit',ev=>{
  const f=ev.target.closest('[data-action]');
  if(!f) return;
  ev.preventDefault();
  const action=f.dataset.action,body=Object.fromEntries(new FormData(f)),button=f.querySelector('.btn');
  button.disabled=true;
  if(action==='reparse'){ui.busy=true;ui.result=null;render()}
  post('api/'+action,JSON.stringify(body)).then(j=>{
    if(action==='reparse'){ui.busy=false;ui.result=j.rows;msg=null;return render()}
    msg={text:j.message};
    if(action==='sub-save'||action==='loan-save') ui.edit=null;
    scrollTo(0,0);
    return loadPage();        // formularze po zapisie wracają do świeżych danych
  }).catch(e=>{if(action==='reparse'){ui.busy=false;render()}button.disabled=false;say(e.message,true)});
});
document.addEventListener('change',async ev=>{
  const el=ev.target,d=el.dataset;
  try{
    if(d.change==='year'){ui.year=el.value;ui.limit=40;render()}
    else if(d.change==='hint') ui.hint=el.value;
    else if(d.change==='period'){ui.period=el.value;loadPage()}
    else if(d.upload&&el.files.length){
      const files=[...el.files],rows=[],started=page;
      ui.busy=true;ui.result=null;msg=null;render();
      for(const file of files){
        try{rows.push((await post('api/upload?hint='+ui.hint,file,{'Content-Type':'application/pdf','X-Filename':encodeURIComponent(file.name)})).row)}
        catch(e){rows.push({Plik:file.name,Wynik:e.message})}
      }
      ui.busy=false;
      if(page===started){ui.result=rows;loadPage()}
    }
    else if(d.attach&&el.files.length){
      const j=await post('api/attach?id='+d.attach,el.files[0],{'Content-Type':'application/pdf'});msg={text:j.message};loadPage()}
    else if(d.drivvo&&el.files.length){
      const j=await post('api/drivvo',el.files[0],{'Content-Type':'text/csv'});msg={text:j.message};loadPage()}
    else if(d.csv&&el.files.length){
      const j=await post('api/csv',el.files[0],{'Content-Type':'text/csv'});say(j.message);el.value=''}
  }catch(e){ui.busy=false;say(e.message,true)}
});
