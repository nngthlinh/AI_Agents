"""Notebook-native control panel. No public server, tunnel or paid call at import."""
from html import escape
import json
from pathlib import Path
import time
import uuid
from threading import RLock
from .agent_core import AgentCore
from .dashboard_store import DashboardStore
from .application_cases import case_ids
from .private_data import private_root, read_catalog
from .cv_knowledge import CVKnowledge
from .review_service import run_review
from .writer_service import run_writer
from .current_review_service import prepare_current_review, run_current_review
from .submission_handoff import prepare_handoff, record_user_receipt
from .application_agent import run_selected
from .persona_specs import persona_snapshot
from .dashboard_snapshot import export_dashboard_snapshot

CONTEXT_TEXT = 'Hồ sơ và điều kiện ứng tuyển được đọc từ dữ liệu riêng của runtime.'


def _persona_registry_html():
    rows = []
    for role, spec in persona_snapshot().items():
        rows.append('<li><b>' + escape(role) + '</b> · ' +
                    escape(spec['persona_id'] + '@' + spec['version']) + ' · ' +
                    escape(', '.join(spec['factual_expertise'] + spec['procedural_expertise'])) + '</li>')
    return ('<details><summary>Persona registry (' + str(len(rows)) + ')</summary><ul>' +
            ''.join(rows) + '</ul></details>')


def persona_status_html(state):
    if not isinstance(state, dict):
        state = {}
    steps = state.get('steps') or []
    if steps:
        rows = []
        for step in steps:
            task = step.get('task') or {}
            trace = (step.get('result_contract') or {}).get('decision_trace') or {}
            rows.append('<li><b>' + escape(str(task.get('agent_role') or step.get('agent') or '?')) + '</b>' +
                        ' · persona ' + escape(str(task.get('persona_version') or '?')) +
                        ' · expertise ' + escape(', '.join(task.get('expertise_versions') or [])) +
                        ' · decision ' + escape(str(trace.get('conclusion') or 'PENDING')) +
                        ' · step ' + escape(str(step.get('status') or 'pending')) + '</li>')
        return ('<p><b>Persona / expertise / decision status</b></p><ul>' + ''.join(rows) +
                '</ul>' + _persona_registry_html())
    trace = state.get('decision_trace') or {}
    persona = state.get('persona') or {}
    evidence = []
    for ref in trace.get('evidence_refs') or []:
        if isinstance(ref, dict):
            evidence.append(str(ref.get('kind', '?')) + ': ' + str(ref.get('value', '?'))[:16])
    return ('<p><b>Persona hiện tại:</b> ' + escape(str(persona.get('role') or trace.get('persona_id') or '?')) +
            ' · v' + escape(str(persona.get('version') or '?')) +
            ' · decision ' + escape(str(trace.get('conclusion') or 'UNKNOWN')) + '</p>' +
            '<p><b>Evidence:</b> ' + escape(' · '.join(evidence) or 'chưa có') + '</p>' +
            '<p><b>Next action:</b> ' + escape(str(trace.get('next_action') or '—')) + '</p>' +
            ('<p><b>Reason:</b> ' + escape(str(state.get('reason'))) + '</p>' if state.get('reason') else '') +
            _persona_registry_html())


class ColabAgent:
    def __init__(self,root):
        self.root=private_root(root)
        self.dashboard=DashboardStore(self.root)
        self.agent=AgentCore(self.root,self.dashboard)
        self.packages=self.agent.packages
        self.knowledge=CVKnowledge(self.root,self.dashboard.folder)
        self.lock=RLock()

    def compare(self):
        run=self.agent.submit('Compare all cases',uuid.uuid4().hex)
        deadline=time.monotonic()+45
        while self.agent.active and time.monotonic()<deadline:time.sleep(.1)
        return next(r for r in self.agent.state()['runs'] if r['id']==run['id'])

    def reviewer(self,uid):
        with self.lock:
            def secret():
                try:
                    from google.colab import userdata
                    return userdata.get('TEAMSOCLO_API_KEY')
                except Exception:
                    raise ValueError('Bật Notebook access cho TEAMSOCLO_API_KEY trong mục Secrets của Colab.') from None
            return run_review(self.root,uid,secret)

    def writer(self,uid):
        with self.lock:
            def secret():
                try:
                    from google.colab import userdata
                    return userdata.get('TEAMSOCLO_API_KEY')
                except Exception:
                    raise ValueError('Bật Notebook access cho TEAMSOCLO_API_KEY trong mục Secrets của Colab.') from None
            return run_writer(self.root,uid,secret)

    def prepare_writer_review(self,uid):
        with self.lock:
            return prepare_current_review(self.root,uid)

    def review_writer_output(self,uid):
        with self.lock:
            def secret():
                try:
                    from google.colab import userdata
                    return userdata.get('TEAMSOCLO_API_KEY')
                except Exception:
                    raise ValueError('Bật Notebook access cho TEAMSOCLO_API_KEY trong mục Secrets của Colab.') from None
            return run_current_review(self.root,uid,secret)

    def submission_handoff(self,uid):
        with self.lock:
            return prepare_handoff(self.root,uid)

    def record_submission_receipt(self,uid,version,confirmation_id,submitted_at):
        with self.lock:
            return record_user_receipt(self.root,uid,version,confirmation_id,submitted_at)

    def export_dashboard_snapshot(self, target_dir):
        """Export persisted Drive data without invoking any runtime action."""
        with self.lock:
            return export_dashboard_snapshot(self.root, target_dir)

    def download_dashboard_snapshot(self):
        import shutil
        from google.colab import files
        target = self.root.parent / ('AI_Job_Hunter_dashboard_snapshot_' + uuid.uuid4().hex[:8])
        manifest = self.export_dashboard_snapshot(target)
        archive = shutil.make_archive(str(target), 'zip', root_dir=target)
        files.download(archive)
        return manifest

def build_panel(root):
    import ipywidgets as w
    from IPython.display import HTML
    control=ColabAgent(root)
    if not case_ids(control.root):
        return w.HTML('<p>Configure a private application case catalog to use this panel.</p>')
    log=w.Output()
    status=w.HTML('Sẵn sàng. Chưa gọi API.')
    busy=False
    buttons=[]
    def button(label,handler,style=''):
        b=w.Button(description=label,button_style=style,layout=w.Layout(width='auto'))
        buttons.append(b)
        def call(_):
            nonlocal busy
            if busy:return
            busy=True
            for item in buttons:item.disabled=True
            try:
                with log:
                    log.clear_output(wait=True)
                    handler()
                status.value='Đã lưu kết quả trên Drive. Chưa gửi/nộp hồ sơ.'
            except Exception as error:
                with log:
                    log.clear_output(wait=True)
                    print(str(error) if isinstance(error,ValueError) else 'Không hoàn tất. Kiểm tra kết nối/Drive; bản đã lưu vẫn được giữ.')
                status.value='Có bước chưa hoàn tất; không tự retry API.'
            finally:
                busy=False
                for item in buttons:item.disabled=False
        b.on_click(call)
        return b
    def nav_button(label,handler):
        b=w.Button(description=label,layout=w.Layout(width='auto'))
        b.on_click(lambda _,action=handler:action())
        return b
    options=[(case['label'], uid) for uid, case in read_catalog(control.root)['cases'].items()]
    job=w.Dropdown(options=options,description='Hồ sơ:')
    def select_job(change):
        if change['new'] != selected_position['uid']:
            p=control.packages.get(change['new'])
            selected_position.update(uid=change['new'],package=p)
    job.observe(select_job,names='value')
    loaded={}
    drafts={}
    editors={kind:w.Textarea(layout=w.Layout(width='100%',height='360px')) for kind in ('cv','letter','answers')}
    active_document={'kind':'cv'}
    editor=w.Textarea(layout=w.Layout(width='100%',height='360px'))
    documents_buffer={kind:'' for kind in editors}
    def select_document(change):
        documents_buffer[active_document['kind']]=editor.value
        active_document['kind']=change['new']
        editor.value=documents_buffer[active_document['kind']]
    doc_nav=w.ToggleButtons(options=[('CV','cv'),('Thư ứng tuyển','letter'),('Ghi chú trả lời','answers')],
                            value='cv',layout=w.Layout(width='100%'))
    doc_nav.observe(select_document,names='value')
    doc_tabs=w.VBox([doc_nav,editor])
    package_info=w.HTML()
    reason=w.Textarea(description='Lý do:',layout=w.Layout(width='100%',height='70px'))
    def remember():
        if loaded:
            documents_buffer[active_document['kind']]=editor.value
            drafts[loaded['job_uid']]=dict(documents_buffer)
    def load_package(change=None):
        if change:remember()
        p=control.packages.get(job.value)
        loaded.clear();loaded.update(p)
        documents_buffer.clear();documents_buffer.update(drafts.get(job.value,p['documents']))
        editor.value=documents_buffer[active_document['kind']]
        origin=p.get('draft_origin')
        if origin is None and p.get('author') in {'assistant_session','assistant_revision'}:
            origin='assistant_prepared_no_runtime_model'
        origin_labels={'assistant_prepared_no_runtime_model':'Bản nháp assistant đã chuẩn bị; không phải output của live Writer model.','user_edited_assistant_draft':'Bản nháp assistant đã được người dùng chỉnh sửa; không phải output của live Writer model.','model_generated_live_api':'Bản này do live Writer API tạo trên Colab; xem provenance và review trước khi dùng.'}
        package_info.value='<b>'+escape(p['status'])+'</b> · '+escape(p['version'][:8])+'<br>'+escape(origin_labels.get(origin,'Nguồn tạo hồ sơ chưa được xác minh.'))+'<br>Thông tin mới ở đầu notebook cần đối chiếu trước khi duyệt; không tự coi bản này sẵn sàng nộp.'
    job.observe(load_package,names='value')
    load_package()
    def save():
        documents=dict(documents_buffer)
        documents[active_document['kind']]=editor.value
        p=control.packages.create(job.value,parent=loaded['version'],edits=documents)
        drafts.pop(job.value,None);load_package()
        print('Đã lưu phiên bản mới: '+p['version'][:8])
    def check():
        result=control.packages.technical_review(job.value,loaded['version'],loaded['content_hash'])
        print('Kiểm tra quy tắc, không phải model review:')
        for issue in result['findings']:print(issue['document']+': '+issue['message'])
    def decision(action):
        documents=dict(documents_buffer)
        documents[active_document['kind']]=editor.value
        if documents!=loaded['documents']:
            raise ValueError('Lưu bản sửa trước khi quyết định.')
        if action=='approve':
            control.packages.review(job.value,loaded['version'],loaded['content_hash'])
        else:control.packages.decision(job.value,loaded['version'],loaded['content_hash'],action,reason.value)
        load_package()
        print('Đã ghi quyết định cho đúng phiên bản; không cho phép nộp.')
    def download():
        from google.colab import files
        p=control.packages.get(job.value)
        target=control.root/'project_review'/(job.value+'-download.zip')
        target.write_bytes(control.packages.artifact(job.value,p['version'],'package.zip'))
        files.download(str(target))
    package_box=w.VBox([job,package_info,doc_tabs,reason,w.HBox([
        button('Lưu bản sửa',save),button('Kiểm tra quy tắc',check),button('Duyệt nội dung',lambda:decision('approve')),
        button('Yêu cầu sửa',lambda:decision('revise')),button('Từ chối',lambda:decision('reject')),button('Tải ZIP/PDF',download)
    ],layout=w.Layout(flex_flow='row wrap'))],layout=w.Layout(display='none'))

    review_job=w.Dropdown(options=options,description='Reviewer:')
    review_result=w.HTML()
    def paid_review():
        result=control.reviewer(review_job.value)
        review=result['result']
        review_result.value='<b>'+escape(review['verdict'])+'</b><p>'+escape(review['summary'])+'</p><ul>'+''.join(
            '<li>'+escape(i['document']+': '+i['reason'])+'<blockquote>'+escape(i['quote'])+'</blockquote></li>'
            for i in review['issues'])+'</ul>'
        print('Kết quả đã lưu; quota thực tế:',result['actual_quota'],'; dùng lại:',result.get('reused_saved_result',False))
    review_box=w.VBox([
        w.HTML('<p>Reviewer dùng nội dung, model và ledger của approval tương ứng.</p>'),
        review_job,button('Chạy reviewer đã duyệt',paid_review,'primary'),review_result])

    writer_job=w.Dropdown(options=options,description='Writer:')
    writer_result=w.HTML()
    def paid_writer():
        try:
            result=control.writer(writer_job.value)
            version=result['package_version']
            writer_result.value='<b>Writer đã tạo package mới '+escape(version[:8])+'</b><p>Đã lưu trên Drive; cần review và duyệt nội dung trước mọi bước nộp.</p>'
            job.value=writer_job.value
            load_package()
            print('Writer payload:',result['writer_record']['payload_hash'],'; quota tính từ usage/rate đã duyệt:',result['writer_record']['actual_quota'],
                  '; dùng lại:',result.get('reused_saved_result',False))
        except ValueError as error:
            writer_result.value=('<b>Writer chưa tạo package mới</b><p>Attempt này đã được giữ hoặc có kết quả không chắc chắn. '
                                 'Không gọi lại, không xoá lock. Kiểm tra ledger Drive trước khi có proposal/approval mới.</p><p><b>Chi tiết:</b> '+escape(str(error))+'</p>')
            print('Writer bị dừng an toàn:',str(error))
    writer_box=w.VBox([
        w.HTML('<p>Writer uses the request approved for the selected package version.</p>'),
        writer_job,button('Chạy Writer đã duyệt',paid_writer,'primary'),writer_result])

    current_review_job=w.Dropdown(options=options,description='Reviewer:')
    current_review_result=w.HTML()
    def prepare_new_review():
        proposal=control.prepare_writer_review(current_review_job.value)
        current_review_result.value='<p>Payload reviewer mới đã ghim: '+escape(proposal['payload_hash'])+'. Chờ duyệt riêng trước khi gọi API.</p>'
    def paid_new_review():
        result=control.review_writer_output(current_review_job.value)
        value=result['result']
        current_review_result.value='<b>'+escape(value['verdict'])+'</b><p>'+escape(value['summary'])+'</p><ul>'+''.join(
            '<li>'+escape(i['document']+': '+i['reason'])+'</li>' for i in value['issues'])+'</ul>'
        print('Reviewer mới đã lưu trên Drive; quota:',result['actual_quota'],'; dùng lại:',result.get('reused_saved_result',False))
    current_review_box=w.VBox([
        w.HTML('<b>Reviewer cho output Writer mới</b><p>Chuẩn bị payload không gọi API. Sau khi duyệt exact payload/model/quota, nút chạy gọi model một lần; kết quả không phải quyền nộp.</p>'),
        current_review_job,
        w.HBox([button('Chuẩn bị payload review',prepare_new_review),button('Chạy review đã duyệt',paid_new_review,'primary')]),
        current_review_result])

    handoff_job=w.Dropdown(options=options,description='Vị trí:')
    handoff_result=w.HTML()
    confirmation=w.Text(description='Mã xác nhận:',layout=w.Layout(width='90%'))
    submitted_at=w.Text(description='Thời điểm:',placeholder='YYYY-MM-DD HH:MM timezone',layout=w.Layout(width='90%'))
    current_handoff={'record':None}
    def show_handoff():
        record=control.submission_handoff(handoff_job.value)
        current_handoff['record']=record
        handoff_result.value=('<b>Hồ sơ đã đủ điều kiện để bạn mở portal.</b><p>Job: '+escape(record['job_uid'])+
                              '; package: '+escape(record['package_version'])+'.</p><p><a href="'+escape(record['portal_url'])+
                              '" target="_blank">Mở trang Apply chính thức</a>. Bạn đăng nhập, upload file và tự bấm Submit. '
                              'Sau đó nhập mã xác nhận bên dưới để lưu receipt trên Drive.</p>')
    def download_handoff():
        record=current_handoff['record']
        if not record: raise ValueError('Chuẩn bị handoff trước khi tải package.')
        from google.colab import files
        files.download(str(control.packages._version_dir(record['job_uid'],record['package_version'])/'package.zip'))
    def save_receipt():
        record=current_handoff['record']
        if not record: raise ValueError('Chuẩn bị handoff trước khi ghi receipt.')
        receipt=control.record_submission_receipt(record['job_uid'],record['package_version'],
                                                  confirmation.value,submitted_at.value)
        handoff_result.value='<b>Đã lưu xác nhận do bạn nhập: '+escape(receipt['confirmation_id'])+'</b><p>Colab không tự bấm Submit.</p>'
    submission_box=w.VBox([
        w.HTML('<b>Nộp trên portal</b><p>Colab chỉ mở cổng chính thức và cung cấp file. Bạn tự bấm Submit cuối cùng; chỉ mã xác nhận do bạn nhập mới ghi trạng thái đã nộp. Handoff bị chặn nếu còn [CONFIRM], thiếu review hoặc chưa duyệt nội dung.</p>'),
        handoff_job,w.HBox([button('Kiểm tra & mở handoff',show_handoff,'primary'),button('Tải package ZIP',download_handoff)]),
        handoff_result,confirmation,submitted_at,button('Lưu receipt sau khi tôi đã nộp',save_receipt)])

    agent_job=w.Dropdown(options=options,description='Batch agent:')
    agent_status=w.HTML()
    agent_persona=w.HTML(persona_status_html({}))
    def advance_agent():
        state=control.run_application_agent(agent_job.value)
        agent_status.value=('<b>'+escape(state['state'])+'</b><p>'+escape(state.get('reason','Checkpoint đã lưu trên Drive.'))+'</p>')
        agent_persona.value=persona_status_html(state)
        print('Checkpoint:',state['job_uid'],state['state'],state.get('package_version',''))
        job.value=agent_job.value
        load_package()
    agent_box=w.VBox([
        w.HTML('<p>Run or resume the workflow for the selected case.</p>'),
        agent_job,button('Chạy / tiếp tục agent',advance_agent,'primary'),agent_status,agent_persona])

    def compare():
        result=control.compare()
        print(result['status'],result.get('message',''))
        for rec in result.get('recommendations',[]):print(rec['label']+': '+rec['reason'])
        for step in result['steps']:print(step.get('agent','')+' — '+step['label']+': '+step['status'])
        agent_persona.value=persona_status_html(result)
    jobs=control.dashboard.state()['jobs']
    selected_position={'uid':None,'package':None}
    jd_detail=w.HTML()
    jd_text=w.Textarea(disabled=True,layout=w.Layout(width='100%',height='360px'))
    def open_position(uid):
        item=next(j for j in jobs if j['job_uid']==uid)
        selected_position.update(uid=uid,package=None)
        package=None
        try:
            if uid in case_ids(control.root):
                from .application_cases import load_case
                from .application_store import hash_json
                case=load_case(control.root,uid)
                snapshot=json.loads((control.root/case['job']['source_snapshot']).read_text(encoding='utf-8'))
                jd_text.value=snapshot.get('text','')
                selected_position['binding']={'cv_version':hash_json(case['profile']),'jd_version':case['job'].get('source_sha256'),'snapshot':case['job']['source_snapshot']}
                package=control.packages.get(uid)
                selected_position['package']=package
                source_url=case['job']['source_url']
                checked=case['job'].get('checked_date','Chưa rõ')
                package_state=(package['status']+' · '+package['version'][:8]) if package else 'Chưa có hồ sơ'
                origin=package.get('draft_origin') if package else None
                if origin is None and package and package.get('author') in {'assistant_session','assistant_revision'}:
                    origin='assistant_prepared_no_runtime_model'
                provenance={'assistant_prepared_no_runtime_model':'Bản nháp assistant đã chuẩn bị; không phải output của live Writer model.',
                            'user_edited_assistant_draft':'Bản nháp assistant đã được người dùng chỉnh sửa; không phải output của live Writer model.',
                            'model_generated_live_api':'Bản do live Writer API tạo trên Colab; xem provenance và review.'}.get(origin,'Nguồn tạo hồ sơ chưa được xác minh.')
            else:
                source_ref=item.get('source_snapshot')
                source_path=control.root/source_ref if source_ref else None
                jd_text.value=(json.loads(source_path.read_text(encoding='utf-8')).get('text','') if source_path and source_path.is_file() else item.get('jd_quote','') or 'Chưa có snapshot JD cho vị trí này.')
                source_url=item.get('source_url','')
                checked=item.get('checked_date','Chưa rõ')
                package_state='Chưa có hồ sơ cho vị trí này'
                provenance='Chưa có package gắn với vị trí này.'
            jd_detail.value=('<h3>'+escape(item['title'])+' — '+escape(item['employer'])+'</h3>'
                             '<p>Trạng thái: '+escape(item.get('current_availability','UNKNOWN'))+' · Hạn: '+escape(str(item.get('deadline') or 'Chưa rõ'))+' · JD kiểm tra: '+escape(str(checked))+'</p>'
                             '<p>Fit: '+escape(item.get('fit_reason','Chưa có đánh giá'))+'<br>Khoảng trống: '+escape(item.get('required_gaps','Chưa rõ'))+'</p>'
                             '<p>Hồ sơ: '+escape(package_state)+'<br>'+escape(provenance)+'</p>'
                             +('<p><a target="_blank" rel="noopener noreferrer" href="'+escape(source_url,quote=True)+'">Mở JD chính thức</a></p>' if source_url else ''))
            if package:job.value=uid
            package_box.layout.display='' if package else 'none'
        except Exception as error:
            jd_text.value='Không thể xác minh JD/binding hiện tại. Không mở hoặc tái sử dụng hồ sơ cũ.'
            jd_detail.value='<p>'+escape(str(error) if isinstance(error,ValueError) else 'Nguồn hoặc phiên bản không khả dụng.')+'</p>'
            package_box.layout.display='none'
        show_section(1)
    rows=[]
    for item in jobs:
        if not item['in_shortlist']:continue
        line=w.HBox([w.HTML('<b>'+escape(item['employer'])+'</b> · '+escape(item['title'])+' · '+escape(str(item.get('deadline') or 'Chưa rõ'))+' · '+escape(item.get('current_availability','UNKNOWN'))),w.Button(description='Xem JD và hồ sơ',layout=w.Layout(width='auto'))])
        line.children[1].on_click(lambda _,uid=item['job_uid']:open_position(uid))
        rows.append(line)
    opportunities=w.VBox([w.HTML('<h3>Shortlist đã lưu</h3><p>Ngày nguồn là snapshot; không coi là đã kiểm tra lại hôm nay.</p>'),*rows,button('So sánh hai hồ sơ + deadline',compare)])
    # package_box is already a dedicated tab below; do not mount the same
    # widget inside position_detail as well, because ipywidgets widgets must
    # have one parent in the rendered tree (Colab can otherwise render only
    # the header and hide the tab contents).
    position_detail=w.VBox([jd_detail,jd_text])

    upload=w.FileUpload(accept='.pdf,.txt',multiple=False,description='Chọn PDF/TXT')
    doc=w.Dropdown(description='Tài liệu:')
    fields=w.Dropdown(description='Trường CV:',layout=w.Layout(width='100%'))
    value=w.Text(description='Giá trị mới:',layout=w.Layout(width='100%'))
    quote=w.Textarea(description='Trích dẫn:',layout=w.Layout(width='100%'))
    page=w.IntText(value=1,description='Trang:')
    extracted=w.Textarea(disabled=True,layout=w.Layout(width='100%',height='180px'))
    proposal=w.Dropdown(description='Đề xuất:',layout=w.Layout(width='100%'))
    diff=w.HTML()
    knowledge_state={}
    def refresh_knowledge():
        knowledge_state.clear();knowledge_state.update(control.knowledge.state())
        doc.options=[(d['name'],d['id']) for d in knowledge_state['documents']]
        fields.options=[(f['value'][:85]+' — '+f['pointer'],f['pointer']) for f in knowledge_state['fields']]
        proposal.options=[(p['status']+' · '+p['pointer'],p['id']) for p in knowledge_state['proposals']]
        show_document();show_diff()
    def show_document(change=None):
        d=next((d for d in knowledge_state.get('documents',[]) if d['id']==doc.value),None)
        extracted.value='\n\n'.join('Trang '+str(i+1)+'\n'+t for i,t in enumerate(d['pages'])) if d else ''
    def show_diff(change=None):
        p=next((p for p in knowledge_state.get('proposals',[]) if p['id']==proposal.value),None)
        diff.value=('<p>Trước: '+escape(p['before'])+'<br>Sau: '+escape(p['after'])+'</p><blockquote>'+escape(p['quote'])+'</blockquote>') if p else ''
    doc.observe(show_document,names='value');proposal.observe(show_diff,names='value')
    def ingest():
        import base64
        content=upload.value
        if not content:raise ValueError('Chọn tệp trước.')
        if isinstance(content,dict):
            name,item=next(iter(content.items()));raw=bytes(item['content'])
        else:
            item=content[0];name=item['name'];raw=bytes(item['content'])
        control.knowledge.upload(name,base64.b64encode(raw).decode())
        refresh_knowledge();print('Đã lưu bằng chứng; chưa thay đổi CV.')
    def propose():
        control.knowledge.propose(doc.value,fields.value,value.value,quote.value,page.value,knowledge_state['version'])
        refresh_knowledge()
    def cv_decide(action):
        p=next((p for p in knowledge_state['proposals'] if p['id']==proposal.value),None)
        if not p:raise ValueError('Chọn đề xuất trước.')
        control.knowledge.decide(p['id'],p['proposal_hash'],action)
        refresh_knowledge();print('Đã lưu. CV mới chờ đối chiếu JD; không tự sửa hồ sơ dẫn xuất.')
    refresh_knowledge()
    knowledge_box=w.VBox([w.HTML('<p>PDF có văn bản/TXT, tối đa 300 KB; chưa có OCR. Duyệt CV mới làm hồ sơ cũ cần đối chiếu lại.</p>'),
        upload,button('Lưu và trích văn bản',ingest),doc,extracted,fields,value,page,quote,
        button('Tạo so sánh trước/sau',propose),proposal,diff,
        w.HBox([button('Duyệt thay đổi CV',lambda:cv_decide('approve')),button('Từ chối thay đổi CV',lambda:cv_decide('reject'))])])
    controls=w.VBox([
        button('Xuất snapshot dashboard cho localhost',lambda:print('Snapshot:',control.download_dashboard_snapshot()['snapshot_id'])) ,
        button('Dừng khẩn cấp',lambda:print(control.agent.stop()['message']),'danger'),
        button('Tiếp tục',lambda:print(control.agent.control('resume'))),
        w.HTML('<p>Dừng khóa tác vụ mới; request HTTP đang chạy phải hoàn tất hoặc timeout. Không tự resume khi mở notebook.</p>')])
    sections=[opportunities,position_detail,package_box,agent_box,writer_box,current_review_box,submission_box,review_box,knowledge_box,controls]
    section_body=w.VBox([sections[0]])
    def show_section(index):
        section_body.children=(sections[index],)
    section_nav=w.HBox([nav_button(title,lambda index=i:show_section(index))
        for i,title in enumerate(['Vị trí','JD chi tiết','Hồ sơ','Agent batch','AI Writer','AI Reviewer mới','Nộp trên portal','Reviewer cũ','Bằng chứng CV','Điều khiển'])],
        layout=w.Layout(flex_flow='row wrap'))
    tabs=w.VBox([section_nav,section_body])
    panel=w.VBox([w.HTML('<h2>AI Job Hunter — Colab</h2><p>'+escape(CONTEXT_TEXT)+'</p>'),status,tabs,log])
    # Keep controller accessible to notebook smoke checks without reading secrets.
    panel._job_hunter_control=control
    panel._job_hunter_sections=sections
    return panel
