"""Build editable English drafts and render PDF/HTML/LaTeX from the same text."""
from html import escape
import json
from pathlib import Path
import re
import sys

from .private_data import private_path, read_catalog

ROOT = Path(__file__).resolve().parents[1]
DEPS = ROOT/'.application_deps'
if DEPS.is_dir() and str(DEPS) not in sys.path:
    sys.path.insert(0, str(DEPS))


def identity(root):
    # Extract locally; contact details never enter a remote model prompt.
    import pymupdf
    source = read_catalog(root).get('cv_source')
    if not source:
        raise ValueError('Configure the original CV path in the private catalog.')
    with pymupdf.open(private_path(root, source)) as pdf:
        text = pdf[0].get_text()
    name = next((line.strip() for line in text.splitlines() if line.strip()), '')
    email = re.search(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', text)
    phone = re.search(r'(?<!\w)\+\d{1,3}(?:[ .()-]*\d){7,14}(?!\d)', text)
    if not name or not email:
        raise ValueError('Chưa đọc được tên/liên hệ từ CV gốc.')
    return {'name': name, 'contact': ' | '.join(x for x in [email.group(), phone.group().strip() if phone else ''] if x),
            'source': source}


def drafts(case, person, facts):
    p = case['profile']
    master, under = p['education']['masters'], p['education']['undergraduate']
    config = case.get('document_profile', {})
    research_layout = case.get('document_layout') == 'research'
    degree_details = master.get('degree_details', {})
    degree_lines = []
    for degree in p['masters_degree_statuses']:
        label = f"{degree['degree']} ({degree['university']})"
        qualification = degree_details.get(label, {}).get('qualification_level', {})
        level = f" (EQF 7)" if qualification.get('value') == 'EQF 7' and qualification.get('evidence_status') == 'USER_APPROVED' else ''
        degree_lines.append(f"- {degree['degree']}, {degree['university']}{level} — {'awarded' if degree['status']=='awarded' else 'award pending'}.")
    education = [
        '## Education',
        f"{master['program']} | {master['period']}",
        f"Programme grade: {master['grade']}. Specialization: {master['specialization']}.",
        *degree_lines,
        *([config['instruction_note']] if config.get('instruction_note') else []),
        f"{config.get('undergraduate_field', under.get('discipline', 'Undergraduate studies'))} | {under['institution']} | {under['period']}",
        f"Graduation thesis: {under['thesis']}.",
    ]
    thesis = ['## MSc research', master['thesis'],
              'Research methods: '+', '.join(master['research_methods'])+'.']
    projects = ['## Selected research projects']
    for index in case['project_order']:
        project = p['research_projects'][index]
        projects += [f"### {project['title']} | {project['period']}"]
        if project['institution']: projects += [project['institution']]
        projects += ['- '+s+'.' if not s.endswith('.') else '- '+s for s in project['activities']]
    experience = ['## Engineering experience']
    for job in p['work_experience']:
        experience += [f"### {job['job_title']} | {job['period']}", job['company']+' | '+job['location']]
        experience += ['- '+s+'.' for s in job['responsibilities']]
    skills = ['## Technical skills', '; '.join(p['technical_expertise'][i] for i in case['skills'])+'.']
    publications = ['## Selected publications']
    if case.get('publication_indices'):
        for index in case['publication_indices']:
            pub = p['publications'][index]
            publications += [f"- {pub['title']}. {pub['venue']}, {pub['year']}."]
    else:
        publications = []
    languages = config.get('languages', [])
    header = ['# '+person['name'], person['contact'], *([config['subtitle']] if config.get('subtitle') else []), case['cv_summary']]
    sections = [education, thesis, projects, experience, skills, publications, languages] if research_layout else [education, skills, experience, thesis, projects, languages]
    cv = '\n\n'.join(header + [line for section in sections for line in section])
    letter = '\n\n'.join(['# '+person['name'], person['contact'],
                          'Re: '+case['job']['title'], *case['letter'], person['name']])
    answers = ['# Application preparation notes',
               'Draft answer bank. These are preparation topics, not verified questions from the application portal. Adapt only after reading the actual form.']
    for title, value in case['answers']: answers += ['## '+title, value]
    english_note = facts['english']
    replacement = config.get('english_note_replacement')
    if replacement and master.get('instruction_languages', {}).get('English') == replacement['profile_value']:
        english_note = english_note.replace(replacement['before'], replacement['after'])
    answers += ['## Evidence still to confirm']
    if research_layout:
        answers += ['Academic ranking: '+(facts['academic_rank'] or '[CONFIRM]'),
                    'English evidence (reconciled with approved Diploma Supplement): '+english_note]
    else:
        answers += ['Comparable full-time experience (months): '+(facts['experience_months'] or '[CONFIRM]')]
    answers += ['Documents: '+facts['documents']]
    return {'cv': cv, 'letter': letter, 'answers': '\n\n'.join(answers)}


def latex_escape(text):
    replacements = {'\\': r'\textbackslash{}', '&': r'\&', '%': r'\%', '$': r'\$', '#': r'\#', '_': r'\_', '{': r'\{', '}': r'\}', '~': r'\textasciitilde{}', '^': r'\textasciicircum{}'}
    return ''.join(replacements.get(c, c) for c in text)


def latex(text):
    body = []
    for block in text.split('\n\n'):
        if block.startswith('### '): body.append(r'\textbf{'+latex_escape(block[4:])+'}\\')
        elif block.startswith('## '): body.append(r'\section*{'+latex_escape(block[3:])+'}')
        elif block.startswith('# '): body.append(r'{\LARGE\bfseries '+latex_escape(block[2:])+'}\\[4pt]')
        else: body.append(latex_escape(block).replace('\n', r'\newline ') + r'\par\medskip')
    return '\n'.join([r'\documentclass[10pt,a4paper]{article}', r'\usepackage[margin=18mm]{geometry}',
                      r'\usepackage{fontspec}', r'\setmainfont{Segoe UI}', r'\usepackage{parskip}',
                      r'\setlength{\parindent}{0pt}', r'\begin{document}', *body, r'\end{document}', ''])


def render(folder, documents, employer):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    if 'Application' not in pdfmetrics.getRegisteredFontNames():
        regular,bold=application_fonts()
        pdfmetrics.registerFont(TTFont('Application', str(regular)))
        pdfmetrics.registerFont(TTFont('ApplicationBold', str(bold)))
    styles = {
        'p': ParagraphStyle('body', fontName='Application', fontSize=9.5, leading=13.2, spaceAfter=5, alignment=TA_LEFT),
        'h1': ParagraphStyle('title', fontName='ApplicationBold', fontSize=19, leading=23, spaceAfter=8, textColor=colors.HexColor('#164f43'), keepWithNext=True),
        'h2': ParagraphStyle('section', fontName='ApplicationBold', fontSize=11.5, leading=15, spaceBefore=10, spaceAfter=5, textColor=colors.HexColor('#164f43'), keepWithNext=True),
        'h3': ParagraphStyle('role', fontName='ApplicationBold', fontSize=9.5, leading=13.2, spaceBefore=4, spaceAfter=3, keepWithNext=True),
    }
    def footer(canvas, doc):
        canvas.setFont('Application', 8)
        canvas.setFillColor(colors.HexColor('#64716c'))
        canvas.drawString(50, 28, employer+' | Application draft')
        canvas.drawRightString(A4[0]-50, 28, str(doc.page))
    for kind, text in documents.items():
        (folder/(kind+'.md')).write_text(text+'\n', encoding='utf-8')
        (folder/(kind+'.tex')).write_text(latex(text), encoding='utf-8')
        story, blocks = [], []
        for block in text.split('\n\n'):
            tag = 'h3' if block.startswith('### ') else 'h2' if block.startswith('## ') else 'h1' if block.startswith('# ') else 'p'
            value = block[len(tag)+1:] if tag.startswith('h') else block
            # h1 needs 2 chars removed, h2 3, h3 4.
            if tag.startswith('h'): value = block[int(tag[1])+1:]
            content = escape(value).replace('\n', '<br/>')
            story.append(Paragraph(content, styles[tag])); blocks.append(f'<{tag}>{content}</{tag}>')
        SimpleDocTemplate(str(folder/(kind+'.pdf')), pagesize=A4, rightMargin=50, leftMargin=50,
                          topMargin=38, bottomMargin=43, title=employer+' — '+kind, author='Applicant').build(story, onFirstPage=footer, onLaterPages=footer)
        html = '<!doctype html><html lang="en"><meta charset="utf-8"><title>'+escape(employer+' — '+kind)+'</title><style>body{font:15px/1.5 "Segoe UI",sans-serif;max-width:760px;margin:40px auto;padding:0 20px;color:#24332d}h1,h2{color:#164f43}h2{font-size:18px;border-bottom:1px solid #ddd}h3{font-size:15px}p{white-space:normal}@media print{body{margin:0}}</style><main>'+''.join(blocks)+'</main></html>'
        (folder/(kind+'.html')).write_text(html, encoding='utf-8')


def application_fonts():
    """Use installed Unicode fonts on Windows or Colab/Linux."""
    candidates = [(Path('C:/Windows/Fonts/segoeui.ttf'),Path('C:/Windows/Fonts/segoeuib.ttf')),
                  (Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'))]
    for regular,bold in candidates:
        if regular.is_file() and bold.is_file(): return regular,bold
    raise ValueError('Thiếu font Unicode. Trên Colab cài fonts-dejavu-core trước khi dựng PDF.')
