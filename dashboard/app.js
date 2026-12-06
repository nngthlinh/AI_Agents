import {state,load,save,visibleJobs,setDraft,clearDraft,hasDraft} from './state.js';
import {render,renderList,renderDetail,views} from './ui.js';
import {icon} from './icons.js';
import {refreshAgent} from './agent.js';

const $=id=>document.getElementById(id);
function fitDetailPanel(){
 const panel=$('job-detail');
 if(innerWidth>1050&&panel){const top=Math.max(16,panel.getBoundingClientRect().top);panel.style.maxHeight=`${Math.max(390,innerHeight-top-16)}px`;}
 else if(panel)panel.style.maxHeight='';
}
let frame;
const scheduleFit=()=>{cancelAnimationFrame(frame);frame=requestAnimationFrame(fitDetailPanel);};
addEventListener('scroll',scheduleFit,{passive:true});addEventListener('resize',scheduleFit);
new MutationObserver(scheduleFit).observe($('job-detail'),{childList:true,subtree:true});
$('search-icon').innerHTML=icon('search');
$('refresh').innerHTML=icon('refresh')+'<span>Làm mới</span>';
let toastTimer;
function toast(message){clearTimeout(toastTimer);$('toast').textContent=message;$('toast').hidden=false;toastTimer=setTimeout(()=>$('toast').hidden=true,3200);}
function error(message){$('error-banner').textContent=message;$('error-banner').hidden=!message;}
function saveIndicator(text,busy=false){$('save-indicator').textContent=text;$('save-indicator').classList.toggle('busy',busy);}
function showRuntimeBanner(){
 const info=state.data?.runtime;
 const banner=$('runtime-banner');
 if(!info||!banner)return;
 banner.innerHTML=`<strong>${info.label}</strong><span>${info.message}</span>`;
 banner.hidden=false;
 document.body.classList.toggle('colab-dashboard',info.mode==='colab-dashboard');
}
function clearFilters(){state.search='';state.country='';state.track='';state.type='';render();}
function navigate(view){
 if(state.saving)return;
 state.view=view;state.mobileDetail=false;state.selected=null;state.detailTab='review';
 state.search='';state.country='';state.track='';state.type='';
 document.body.classList.remove('detail-is-open');
 history.replaceState(null,'',view==='shortlist'?'/':`/#${view}`);
 render();window.scrollTo({top:0,behavior:'smooth'});
}
async function commit(fields){
 if(state.saving||!state.selected)return;
 const uid=state.selected;
 state.saving=true;error('');saveIndicator('Đang lưu…',true);renderDetail();
 try{
  await save(uid,fields);
  if(Object.hasOwn(fields,'comments'))clearDraft(uid);
  saveIndicator('Đã lưu vào Excel');toast('Đã lưu thay đổi của bạn');
  state.saving=false;render({filters:false});
 }catch(e){state.saving=false;saveIndicator('Chưa lưu được');error(e.message);renderDetail();}
}
document.addEventListener('click',event=>{
 const nav=event.target.closest('[data-nav]');if(nav){navigate(nav.dataset.nav);return;}
 if(event.target.closest('[data-clear-filters]')){clearFilters();return;}
 const job=event.target.closest('[data-job]');if(job&&!state.saving){state.selected=job.dataset.job;state.detailTab='review';state.mobileDetail=matchMedia('(max-width: 1050px)').matches;renderList();renderDetail();if(state.mobileDetail)$('job-detail').querySelector('[data-close-detail]').focus();return;}
 const tab=event.target.closest('[data-tab]');if(tab){state.detailTab=tab.dataset.tab;renderDetail();return;}
 const decision=event.target.closest('[data-decision]');if(decision){commit({decision:decision.dataset.decision});return;}
 if(event.target.closest('[data-close-detail]')){state.mobileDetail=false;renderDetail();document.querySelector(`[data-job="${CSS.escape(state.selected)}"]`)?.focus();return;}
 if(event.target.closest('#save-notes')){commit({comments:$('job-notes').value});}
});
document.addEventListener('input',event=>{
 if(event.target.id==='job-notes'){
  setDraft(state.selected,event.target.value);$('draft-status').textContent='Có bản nháp chưa lưu';
 }
});
document.addEventListener('change',event=>{
 if(event.target.id==='application-status')commit({application_status:event.target.value});
});
$('search').addEventListener('input',e=>{state.search=e.target.value;render({filters:false});});
for(const [id,key] of [['country-filter','country'],['track-filter','track'],['type-filter','type'],['sort','sort']])$(id).addEventListener('change',e=>{state[key]=e.target.value;render({filters:false});});
$('clear-filters').addEventListener('click',clearFilters);
$('refresh').addEventListener('click',async()=>{
 if(state.saving)return;
 $('refresh').disabled=true;error('');
 try{await load();showRuntimeBanner();if(state.view==='agent')await refreshAgent();render();saveIndicator('Đã đọc dữ liệu mới nhất');toast('Đã đọc lại dữ liệu đã lưu');}catch(e){error(e.message);}
 finally{$('refresh').disabled=false;}
});
document.addEventListener('keydown',event=>{
 if(event.key==='/'&&!/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)&&!['activity','agent'].includes(state.view)){event.preventDefault();$('search').focus();}
 if(event.key==='Escape'&&state.mobileDetail){state.mobileDetail=false;renderDetail();}
 if((event.ctrlKey||event.metaKey)&&event.key==='Enter'&&document.activeElement.id==='job-notes'){event.preventDefault();commit({comments:$('job-notes').value});}
 if(event.key==='Tab'&&state.mobileDetail){const elements=[...$('job-detail').querySelectorAll('button:not(:disabled),a[href],select:not(:disabled),textarea')];const first=elements[0],last=elements.at(-1);if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus();}else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus();}}
});
window.addEventListener('beforeunload',event=>{if(state.saving||state.data?.jobs.some(hasDraft)){event.preventDefault();event.returnValue='';}});
try{
 const hash=location.hash.slice(1);if(Object.hasOwn(views,hash))state.view=hash;
 await load();showRuntimeBanner();render();
}catch(e){error(e.message||'Không kết nối được dashboard.');$('job-list').textContent='Chưa mở được dữ liệu. Bấm Làm mới để thử lại.';}
