import {state,request} from './state.js';
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const labels={cv:'CV theo JD',letter:'Cover Letter / Thư ứng tuyển',answers:'Answers / Ghi chú trả lời',review_log:'Log tranh luận Writer–Reviewer'};
const statuses={pending:'Chờ',running:'Đang làm',done:'Xong',failed:'Chưa xong',completed:'Hoàn tất',queued:'Đã nhận',cancelled:'Đã dừng',interrupted:'Bị gián đoạn'};
let data=null,selected=null,documentKind='cv',busy=false,poll=null,message='',goalDraft='';
let decisionDraft='';
let factDraft=null;try{factDraft=JSON.parse(sessionStorage.getItem('application-facts-draft')||'null');}catch{}
let drafts={};try{drafts=JSON.parse(sessionStorage.getItem('application-edits-v1')||'{}');}catch{}
const key=p=>p.job_uid+'/'+p.version;
const dirty=p=>!!p&&!!drafts[key(p)]&&JSON.stringify(drafts[key(p)])!==JSON.stringify(p.documents);
const values=p=>drafts[key(p)]||p.documents;
const artifact=(p,file)=>`/api/applications/${encodeURIComponent(p.job_uid)}/${p.version}/${file}`;
const post=(path,body)=>request(path,{method:'POST',headers:{'Content-Type':'application/json','X-JobHunter-Token':state.data.token},body:JSON.stringify(body)});
function persist(){try{sessionStorage.setItem('application-edits-v1',JSON.stringify(drafts));}catch{}}
export const hasApplicationDraft=()=>!!factDraft||(data&&Object.values(data.packages).some(dirty));

function runHtml(){
 const runs=data.runs;
 if(!runs.length)return '<p class="small-copy">Chưa chạy nhiệm vụ từ dashboard. Hai bộ hồ sơ ban đầu đã được chuẩn bị trong phiên làm việc với Codex.</p>';
 const r=runs[0];
 return `<div class="agent-run-heading"><strong>${esc(r.goal)}</strong><span class="tag ${r.status==='completed'?'positive':'amber'}">${esc(statuses[r.status]||r.status)}</span>${data.active?'<button class="button outline" data-agent-stop>Dừng</button>':''}</div><ol class="agent-steps">${r.steps.map(s=>`<li class="step-${s.status}"><span>${esc(statuses[s.status])}</span><div><strong>${esc(s.label)}</strong>${s.result?`<p>${esc(s.result)}</p>`:''}</div></li>`).join('')}</ol><p class="agent-result">${esc(r.message)}</p>${r.deadline_plan?`<div class="quiet-note">${r.deadline_plan.map(x=>`${esc(x.job_uid)} · hạn ${esc(x.deadline)}`).join('<br>')}</div>`:''}<details><summary>Lịch sử ${runs.length} nhiệm vụ · không gọi API AI trong các lần chạy này</summary>${runs.map(x=>`<p class="small-copy">${esc(new Date(x.created_at).toLocaleString('vi-VN'))} · ${esc(x.goal)} · ${esc(statuses[x.status]||x.status)}</p>`).join('')}</details>`;
}
function safeHref(value){try{const u=new URL(value);return ['https:','http:','mailto:'].includes(u.protocol)?esc(u.href):'#';}catch{return '#';}}
function recommendationHtml(r){
 const job=state.data.jobs.find(x=>x.job_uid===r.job_uid);
 const due=r.deadline&&r.deadline!=='9999-12-31'?`Hạn ${esc(r.deadline)}`:'Không nêu hạn';
 const applyUrl=safeHref(job?.application_url||r.source_url);
 return `<article class="agent-case"><div class="agent-case-top"><h2>${esc(r.label)}</h2><span class="tag">${due}</span></div><p class="agent-focus">${esc(r.focus)} · ${esc(r.recommendation)}</p><p>${esc(r.reason)}</p><details><summary>Chi tiết nộp hồ sơ & điều kiện</summary><p>${esc(r.tradeoff)}</p><p>${esc(r.eligibility)}</p><p>${esc(r.permit_note)}</p><p>${applyUrl!=='#'?`<a class="text-link" href="${applyUrl}" target="_blank" rel="noopener noreferrer">Mở link nộp ↗</a>`:''} ${r.source_url?`· <a class="text-link" href="${safeHref(r.source_url)}" target="_blank" rel="noopener noreferrer">Đọc JD gốc ↗</a>`:''}</details><div class="agent-user-decision">Lựa chọn của bạn: <strong>${esc(job?.decision||'Chưa chọn')}</strong></div><div class="agent-actions"><button class="button primary" data-package="${esc(r.job_uid)}">Mở hồ sơ & Log</button></div></article>`;
}
function packageHtml(){
 const p=data.packages[selected],r=data.recommendations.find(x=>x.job_uid===selected);
 if(!r)return '<div class="inline-empty">Chưa có hồ sơ ứng tuyển.</div>';
 if(!p)return `<div class="inline-empty">Chưa có thư mục hồ sơ đồng bộ cho ${esc(r.label)}.</div>`;
 const sub=p.submission_info||{};
 const applyHref=safeHref(sub.application_url||sub.source_url||r.source_url);
 const paused=p.paused_questions&&p.paused_questions.length?`<div class="quiet-note"><strong>Tạm dừng — Cần bạn bổ sung dữ kiện:</strong><ul>${p.paused_questions.map(q=>`<li>${esc(q)}</li>`).join('')}</ul></div>`:'';
 const filesLinks=(p.files||[]).map(f=>`<a class="text-link" href="${artifact(p,encodeURIComponent(f))}">${esc(f)} ↓</a>`).join(' · ');
 return `${modelReviewHtml(p)}${paused}<div class="agent-package-heading"><div><h2>Hồ sơ ${esc(r.label)}</h2><p class="small-copy">${esc(p.status)}${p.rounds_completed?` · ${esc(p.rounds_completed)} vòng Writer–Reviewer`:''}</p></div><div>${applyHref!=='#'?`<a class="button primary" href="${applyHref}" target="_blank" rel="noopener noreferrer">Mở link nộp (${esc(sub.application_method||'Portal')}) ↗</a>`:''}</div></div><div class="agent-document-tabs" role="tablist" aria-label="Tài liệu ứng tuyển">${Object.entries(labels).map(([k,label])=>`<button role="tab" aria-selected="${k===documentKind}" class="button ${k===documentKind?'primary':'outline'}" data-document="${k}">${label}</button>`).join('')}</div><div class="agent-editor-toolbar"><span>Chế độ đọc kết quả đồng bộ từ Colab (read-only)</span><div>${filesLinks}</div></div><label class="sr-only" for="application-editor">Nội dung ${esc(labels[documentKind])}</label><textarea id="application-editor" readonly spellcheck="false">${esc((values(p)[documentKind])||'(Chưa có nội dung trong mục này)')}</textarea><details><summary>Checklist & phương thức nộp</summary><ul>${(r.checklist||[]).map(x=>`<li>${esc(x)}</li>`).join('')}<li>Không tự động nộp hồ sơ; kiểm tra kỹ lại tài liệu trước khi gửi.</li></ul></details>`;
}
export function renderAgent(){
 const container=document.getElementById('agent-view');
 if(!data){container.innerHTML='<div class="surface">Đang mở hồ sơ đồng bộ…</div>';refreshAgent().catch(showError);return;}
 const recommendations=data.recommendations||[];
 if(!recommendations.some(caseInfo=>caseInfo.job_uid===selected))selected=recommendations[0]?.job_uid??null;
 const leading=recommendations[0];
 container.innerHTML=`<div id="agent-message" class="agent-message" role="status" ${message?'':'hidden'}>${esc(message)}</div><section class="surface agent-brief"><span class="tag positive">Snapshot Mirror · Read-Only</span><h2>${leading?esc(leading.label):"Chưa có job trong Shortlist"}</h2><p>${esc(data.explanation||'')}</p></section><section class="agent-case-grid">${recommendations.map(recommendationHtml).join('')}</section><section class="surface agent-package" id="agent-package"><div class="agent-package-switch"><label for="package-job">Chọn hồ sơ shortlist</label><select id="package-job">${recommendations.map(x=>`<option value="${esc(x.job_uid)}" ${selected===x.job_uid?'selected':''}>${esc(x.label)}</option>`).join('')}</select></div><div id="agent-package-body">${packageHtml()}</div></section>`;
}
function showError(error){message=error.message||String(error);const el=document.getElementById('agent-message');if(el){el.textContent=message;el.hidden=false;el.scrollIntoView({block:'nearest'});}}
export async function refreshAgent(){data=await request('/api/agent');if(state.view==='agent')renderAgent();schedulePoll();}
function schedulePoll(){clearTimeout(poll);if(data.active)poll=setTimeout(async()=>{try{data=await request('/api/agent');if(state.view==='agent'){const body=document.getElementById('agent-run-body');if(body)body.innerHTML=runHtml();if(!data.active)renderAgent();}schedulePoll();}catch(e){showError(e);}},1400);}
async function action(fn){if(busy)return;busy=true;message='';try{await fn();await refreshAgent();}catch(e){showError(e);}finally{busy=false;if(state.view==='agent')renderAgent();}}
async function submit(goal){
 if(state.data?.runtime?.mode==='colab-dashboard'){
  message='Tác vụ model/agent phải chạy trên Colab. Localhost không gọi API và không giả lập kết quả live.';
  if(state.view==='agent')renderAgent();
  return;
 }
 await action(async()=>{await post('/api/agent/tasks',{goal,request_id:crypto.randomUUID()});goalDraft='';message='Đã nhận nhiệm vụ. Tiến trình được lưu trên máy.';});
}
document.addEventListener('input',e=>{if(e.target.id==='decision-reason')decisionDraft=e.target.value;if(['fact-months','fact-rank','fact-documents'].includes(e.target.id)){factDraft={revision:factDraft?.revision||data.facts.revision,values:{experience_months:document.getElementById('fact-months').value,academic_rank:document.getElementById('fact-rank').value,documents:document.getElementById('fact-documents').value}};sessionStorage.setItem('application-facts-draft',JSON.stringify(factDraft));}if(e.target.id==='agent-goal')goalDraft=e.target.value;if(e.target.id==='application-editor'){const p=data.packages[selected];drafts[key(p)]={...values(p),[documentKind]:e.target.value};persist();document.getElementById('application-edit-state').textContent='Có thay đổi chưa lưu';document.querySelector('[data-package-review]').disabled=true;}});
document.addEventListener('change',e=>{if(e.target.id==='package-job'){selected=e.target.value;documentKind='cv';document.getElementById('agent-package-body').innerHTML=packageHtml();}});
document.addEventListener('keydown',e=>{if(e.key==='Enter'&&e.target.id==='agent-goal'){e.preventDefault();submit(goalDraft);}});
document.addEventListener('click',e=>{
 if(e.target.closest('[data-agent-resume]')){action(()=>post('/api/agent/control',{action:'resume'}));return;}
 const toggle=e.target.closest('[data-module-toggle]');if(toggle){action(()=>post('/api/agent/control',{action:'module',module:toggle.dataset.moduleToggle,enabled:!data.controls.modules[toggle.dataset.moduleToggle]}));return;}
 if(e.target.closest('[data-package-check]')){action(async()=>{const p=data.packages[selected];await post(`/api/applications/${selected}/check`,{version:p.version,content_hash:p.content_hash});message='Đã kiểm tra quy tắc. Đây chưa phải review bằng model độc lập.';});return;}
 const decision=e.target.closest('[data-package-decision]');if(decision){action(async()=>{const p=data.packages[selected];if(dirty(p))throw Error('Lưu bản sửa trước khi quyết định.');await post(`/api/applications/${selected}/decision`,{version:p.version,content_hash:p.content_hash,action:decision.dataset.packageDecision,reason:decisionDraft});decisionDraft='';message='Đã lưu quyết định và lý do cho đúng phiên bản.';});return;}

 if(e.target.closest('[data-recover-draft]')){const p=data.packages[selected];const old=Object.keys(drafts).find(k=>k.startsWith(selected+'/')&&k!==key(p));if(old){drafts[key(p)]={...drafts[old]};delete drafts[old];persist();renderAgent();}return;}
 if(e.target.closest('[data-agent-send]')){submit(goalDraft);return;}
 const goal=e.target.closest('[data-goal]');if(goal){submit(goal.dataset.goal);return;}
 if(e.target.closest('[data-agent-stop]')){action(()=>post('/api/agent/stop',{}));return;}
 const button=e.target.closest('[data-package]');if(button){selected=button.dataset.package;renderAgent();document.getElementById('agent-package').scrollIntoView({behavior:'smooth',block:'start'});return;}
 const tab=e.target.closest('[data-document]');if(tab){documentKind=tab.dataset.document;document.getElementById('agent-package-body').innerHTML=packageHtml();return;}
 if(e.target.closest('[data-package-save]')){action(async()=>{const p=data.packages[selected];await post(`/api/applications/${selected}/versions`,{parent:p.version,documents:values(p)});delete drafts[key(p)];persist();message='Đã lưu phiên bản mới. Bản cũ và lịch sử duyệt được giữ.';});return;}
 if(e.target.closest('[data-package-review]')){action(async()=>{const p=data.packages[selected];await post(`/api/applications/${selected}/review`,{version:p.version,content_hash:p.content_hash});message='Đã ghi nhận bạn duyệt nội dung phiên bản này. Chưa gửi hồ sơ.';});return;}
 if(e.target.closest('[data-facts-save]')){action(async()=>{const values={experience_months:document.getElementById('fact-months').value,academic_rank:document.getElementById('fact-rank').value,documents:document.getElementById('fact-documents').value};await post('/api/agent/facts',{values,revision:factDraft?.revision||data.facts.revision});factDraft=null;sessionStorage.removeItem('application-facts-draft');message='Đã lưu thông tin. Khuyến nghị được cập nhật; hãy rà và lưu bản hồ sơ mới trước khi duyệt lại.';});}
});
window.addEventListener('beforeunload',e=>{if(busy||hasApplicationDraft()){e.preventDefault();e.returnValue='';}});

function controlsHtml(){
 const c=data.controls;if(!c)return '';
 const names={prepare:'Soạn hồ sơ',verify:'Kiểm tra nguồn',compare:'So sánh',plan:'Kế hoạch'};
 return `<section class="surface"><h2>Điều khiển tác vụ</h2><p>${c.stopped?'Đã dừng — trạng thái được giữ sau khi mở lại.':'Có thể nhận nhiệm vụ trong phạm vi đã cho phép.'}</p><div class="agent-actions"><button class="button outline" data-agent-stop>Dừng khẩn cấp</button><button class="button outline" data-agent-resume ${!c.stopped||data.active?'disabled':''}>Tiếp tục</button>${Object.entries(c.modules).map(([k,v])=>`<button class="button outline" data-module-toggle="${k}" ${data.active?'disabled':''}>${names[k]}: ${v?'Bật':'Tắt'}</button>`).join('')}</div></section>`;
}
function reviewHtml(p){
 const r=p.technical_review;
 return `<details open><summary>Kiểm tra và phản hồi hồ sơ</summary><p>Trạng thái: ${esc(p.workflow_state)}. Kiểm tra quy tắc không thay thế model review hoặc xác minh cá nhân.</p><button class="button outline" data-package-check ${busy||dirty(p)||p.facts_changed?'disabled':''}>Kiểm tra bản đã lưu</button>${r?`<ul>${r.findings.map(f=>`<li>${esc(labels[f.document])}: ${esc(f.message)}${f.paragraphs?`<details><summary>Đoạn cần đối chiếu</summary>${f.paragraphs.map(t=>`<p>${esc(t)}</p>`).join('')}</details>`:''}</li>`).join('')}</ul>`:''}<label for="decision-reason">Lý do / yêu cầu sửa</label><textarea id="decision-reason" rows="2" maxlength="2000">${esc(decisionDraft)}</textarea><div class="agent-actions"><button class="button outline" data-package-decision="revise" ${busy||dirty(p)?'disabled':''}>Yêu cầu sửa</button><button class="button outline" data-package-decision="reject" ${busy||dirty(p)?'disabled':''}>Từ chối bản này</button></div><details><summary>Lịch sử quyết định</summary>${(p.workflow_history||[]).map(x=>`<p>${esc(x.state)} · ${esc(x.reason)}</p>`).join('')}</details></details>`;
}

function modelReviewHtml(p){
 const r=p.model_review;
 if(!r)return '<p class="small-copy">Reviewer API: chưa có kết quả cho phiên bản này. Pilot đã chuẩn bị riêng, cần duyệt phạm vi/quota và cấp key trước khi chạy.</p>';
 return `<details open><summary>Kết luận ${esc(r.model)}</summary><p>${esc(r.result.summary)}</p><p>Trạng thái: <strong>${esc(r.result.verdict)}</strong></p>${r.result.issues.length?`<ul>${r.result.issues.map(i=>`<li>${esc(i.document)} — ${esc(i.reason)}${i.quote?`<blockquote>${esc(i.quote)}</blockquote>`:''}</li>`).join('')}</ul>`:''}<p class="small-copy">Đây là nhận xét của Reviewer; bạn cần tự kiểm tra trước khi nộp.</p></details>`;
}
