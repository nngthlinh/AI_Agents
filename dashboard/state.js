export const state={data:null,view:'shortlist',selected:null,detailTab:'review',search:'',country:'',track:'',type:'',sort:'priority',saving:false,mobileDetail:false};
const key='jobhunter-note-drafts-v1';
let drafts={};
try{drafts=JSON.parse(sessionStorage.getItem(key)||'{}');}catch{drafts={};}
export function draftFor(job){return Object.hasOwn(drafts,job.job_uid)?drafts[job.job_uid]:job.comments;}
export function setDraft(uid,value){drafts[uid]=value;try{sessionStorage.setItem(key,JSON.stringify(drafts));}catch{}}
export function clearDraft(uid){delete drafts[uid];try{sessionStorage.setItem(key,JSON.stringify(drafts));}catch{}}
export function hasDraft(job){return draftFor(job)!==job.comments;}
export const folded=value=>String(value||'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').replace(/đ/g,'d').toLowerCase();
export const roleGroup=j=>/graduate/i.test(j.role_type)?'Graduate':/intern|trainee/i.test(j.role_type)?'Internship / Trainee':/Research Assistant/i.test(j.role_type)?'Research Assistant':/PhD/i.test(j.role_type)?'PhD':'Engineering / Khác';
export function visibleJobs(){
 if(!state.data)return [];
 const query=folded(state.search);
 return state.data.jobs.filter(j=>{
  if(state.view==='shortlist'&&!j.in_shortlist)return false;
  if(state.view==='low_match'&&!j.in_low_match)return false;
  if(state.view==='interested'&&j.decision!=='Quan tâm')return false;
  if(state.view==='tracking'&&['','Chưa ứng tuyển'].includes(j.application_status))return false;
  return (!state.country||j.country===state.country)&&(!state.track||(j.tracks||[]).includes(state.track))&&(!state.type||roleGroup(j)===state.type)&&(!query||folded([j.title,j.employer,j.professor_or_group,j.fit_reason,j.match_reason,j.country,j.package_status,j.reviewer_verdict,...(j.cv_evidence||[]).map(e=>e.quote)].join(' ')).includes(query));
 }).sort((a,b)=>state.sort==='deadline'?(a.deadline||'9999').localeCompare(b.deadline||'9999'):state.sort==='employer'?a.employer.localeCompare(b.employer):(a.priority??999)-(b.priority??999));
}
export function acceptData(data){
 state.data=data;
 if(!state.selected)state.selected=visibleJobs()[0]?.job_uid||null;
}
export async function request(path,options={}){
 const response=await fetch(path,{cache:'no-store',...options});
 const data=await response.json();
 if(!response.ok){const error=new Error(data.error||'Không kết nối được dữ liệu.');error.status=response.status;throw error;}
 return data;
}
export async function load(){acceptData(await request('/api/state'));}
export async function save(uid,fields){
 const result=await request(`/api/jobs/${encodeURIComponent(uid)}/feedback`,{method:'PATCH',headers:{'Content-Type':'application/json','X-JobHunter-Token':state.data.token},body:JSON.stringify({fields,revision:state.data.revision})});
 acceptData(result);
}
