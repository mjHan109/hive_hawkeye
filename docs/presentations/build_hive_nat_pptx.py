#!/usr/bin/env python3
"""Generate hive-nat-nms-agent-overview.pptx (Korean).

Install:
    pip install python-pptx

한글: a:latin + a:ea + 맑은 고딕. 발표용: 다크 배경·좌측 악센트·타이포 계층·푸터.
"""

from __future__ import annotations

from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.lang import MSO_LANGUAGE_ID
from pptx.enum.shapes import MSO_SHAPE, MSO_SHAPE_TYPE, PP_PLACEHOLDER
from pptx.enum.text import PP_ALIGN
from pptx.oxml import parse_xml
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

KOREAN_FONT = "Malgun Gothic"

# 테마 (GitHub-style dark + 주황 악센트)
C_BG = RGBColor(13, 17, 23)
C_ACCENT = RGBColor(240, 136, 62)
C_TEXT = RGBColor(230, 237, 243)
C_MUTED = RGBColor(139, 148, 158)
C_FOOTER = RGBColor(88, 96, 105)


def _ensure_ea_typeface(r_pr, font_name: str) -> None:
    existing = r_pr.findall(qn("a:ea"))
    if existing:
        existing[0].set("typeface", font_name)
        return
    ea = parse_xml(
        "<a:ea xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" "
        f'typeface="{font_name}"/>'
    )
    latin = r_pr.latin
    if latin is not None:
        latin.addnext(ea)
    else:
        r_pr.insert(0, ea)


def _apply_korean_to_run(run, font_name: str) -> None:
    run.font.name = font_name
    run.font.language_id = MSO_LANGUAGE_ID.KOREAN
    r_pr = run._r.get_or_add_rPr()
    _ensure_ea_typeface(r_pr, font_name)


def _iter_shapes(shapes):
    for shape in shapes:
        yield shape
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _iter_shapes(shape.shapes)


def apply_korean_font(prs: Presentation, font_name: str = KOREAN_FONT) -> None:
    for slide in prs.slides:
        for shape in _iter_shapes(slide.shapes):
            if not shape.has_text_frame:
                continue
            for para in shape.text_frame.paragraphs:
                for run in para.runs:
                    _apply_korean_to_run(run, font_name)


def _send_shape_behind_placeholders(slide, shape) -> None:
    sp = shape._element
    sp_tree = sp.getparent()
    sp_tree.remove(sp)
    sp_tree.insert(2, sp)


def style_slide_surface(slide, prs: Presentation) -> None:
    """다크 배경 + 좌측 악센트 스트립."""
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = C_BG

    bar = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE,
        0,
        0,
        Inches(0.13),
        prs.slide_height,
    )
    bar.fill.solid()
    bar.fill.fore_color.rgb = C_ACCENT
    bar.line.fill.background()
    _send_shape_behind_placeholders(slide, bar)


def add_slide_footer(slide, prs: Presentation, page: int, total: int) -> None:
    box = slide.shapes.add_textbox(
        Inches(0.4),
        Inches(7.02),
        Inches(12.4),
        Inches(0.38),
    )
    box.name = "HiveDeckFooter"
    tf = box.text_frame
    tf.clear()
    p = tf.paragraphs[0]
    p.text = f"hive_proj · Hive × NAT · NMS 알람 에이전트    {page} / {total}"
    p.alignment = PP_ALIGN.RIGHT
    run = p.runs[0]
    run.font.size = Pt(10)
    run.font.color.rgb = C_FOOTER
    run.font.name = KOREAN_FONT
    run.font.language_id = MSO_LANGUAGE_ID.KOREAN
    r_pr = run._r.get_or_add_rPr()
    _ensure_ea_typeface(r_pr, KOREAN_FONT)


def _is_main_text_placeholder(ph_type) -> bool:
    """제목·내용 레이아웃에서 본문 상자는 종종 BODY가 아니라 OBJECT로 잡힘."""
    return ph_type in (
        PP_PLACEHOLDER.BODY,
        PP_PLACEHOLDER.OBJECT,
        PP_PLACEHOLDER.VERTICAL_BODY,
    )


def apply_text_theme(prs: Presentation) -> None:
    """플레이스홀더별 색·굵기·크기 (본문은 밝은 회색 고정)."""
    for idx, slide in enumerate(prs.slides):
        is_title_slide = idx == 0
        for shape in _iter_shapes(slide.shapes):
            if not shape.has_text_frame:
                continue
            if getattr(shape, "name", "") == "HiveDeckFooter":
                continue
            if not shape.is_placeholder:
                continue

            ph_type = shape.placeholder_format.type
            tf = shape.text_frame
            tf.word_wrap = True

            for para in tf.paragraphs:
                # 마스터에서 물려온 검정 글자 방지: 단락 기본(defRPr)에도 색·크기 지정
                if is_title_slide:
                    if ph_type in (PP_PLACEHOLDER.CENTER_TITLE, PP_PLACEHOLDER.TITLE):
                        para.font.size = Pt(28)
                        para.font.color.rgb = C_TEXT
                    elif ph_type == PP_PLACEHOLDER.SUBTITLE:
                        para.font.size = Pt(12)
                        para.font.color.rgb = C_MUTED
                else:
                    if ph_type in (PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE):
                        para.font.size = Pt(20)
                        para.font.color.rgb = C_ACCENT
                        para.font.bold = True
                    elif _is_main_text_placeholder(ph_type):
                        para.font.size = Pt(12)
                        para.font.color.rgb = C_TEXT
                    elif ph_type == PP_PLACEHOLDER.SUBTITLE:
                        para.font.size = Pt(12)
                        para.font.color.rgb = C_MUTED

                for run in para.runs:
                    run.font.name = KOREAN_FONT
                    r_pr = run._r.get_or_add_rPr()
                    _ensure_ea_typeface(r_pr, KOREAN_FONT)

                    if is_title_slide:
                        if ph_type in (PP_PLACEHOLDER.CENTER_TITLE, PP_PLACEHOLDER.TITLE):
                            run.font.bold = True
                            run.font.size = Pt(28)
                            run.font.color.rgb = C_TEXT
                        elif ph_type == PP_PLACEHOLDER.SUBTITLE:
                            run.font.size = Pt(12)
                            run.font.color.rgb = C_MUTED
                            run.font.bold = False
                    else:
                        if ph_type in (PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE):
                            run.font.bold = True
                            run.font.size = Pt(20)
                            run.font.color.rgb = C_ACCENT
                        elif _is_main_text_placeholder(ph_type):
                            run.font.size = Pt(12)
                            run.font.color.rgb = C_TEXT
                            run.font.bold = False
                        elif ph_type == PP_PLACEHOLDER.SUBTITLE:
                            run.font.size = Pt(12)
                            run.font.color.rgb = C_MUTED


def add_bullet_slide(prs, title: str, bullets: list[str]):
    layout = prs.slide_layouts[1]
    slide = prs.slides.add_slide(layout)
    slide.shapes.title.text = title
    body = slide.placeholders[1].text_frame
    body.clear()
    for i, line in enumerate(bullets):
        if i == 0:
            p = body.paragraphs[0]
        else:
            p = body.add_paragraph()
        p.text = line
        p.level = 0
        p.space_after = Pt(6)
    body.margin_left = Inches(0.08)
    body.margin_right = Inches(0.35)
    return slide


def main():
    out = Path(__file__).resolve().parent / "hive-nat-nms-agent-overview.pptx"
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)

    # 타이틀
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    slide.shapes.title.text = (
        'Hive가 "스스로" 움직이는 것처럼 보일 때,\n실제로 일어나는 일'
    )
    subtitle = slide.placeholders[1]
    subtitle.text = (
        "hive_proj · Option 2\n"
        "NMS 알람 조회·요약 — 그래프 오케스트레이션 · NAT(도구) · MCP 브리지"
    )

    add_bullet_slide(
        prs,
        "한 줄 요약",
        [
            "Hive는 미리 정의한 노드(단계) 그래프를 따라가며, 각 노드에서 LLM이 프롬프트·도구 호출·출력(set_output)을 수행합니다.",
            "“혼자 오케스트레이션”처럼 보이는 것은 워커가 그래프 규칙에 따라 다음 노드로 넘기기 때문입니다.",
            "DB 조회·툴 실행은 NAT(nat serve, ReAct), Hive는 질의 정리 → NAT 호출 → 한국어 응답·재시도·실패 분기를 담당합니다.",
        ],
    )

    add_bullet_slide(
        prs,
        "역할 분리 (Option 2)",
        [
            "Hive — 워크플로 오케스트레이션, 타임아웃·재시도, 진입점(채팅·웹훅), 한국어 요약 정책",
            "NAT — @register_function 도구 실행, NMS DB/API, nat serve → OpenAI 호환 HTTP API",
            "연결 — MCP nat_chat → nat_mcp_server.py(STDIO) → NAT HTTP",
        ],
    )

    add_bullet_slide(
        prs,
        "데이터 흐름",
        [
            "사용자(한국어) → intake: 주제 판단 · NAT용 문장 정리",
            "→ nat-query: MCP nat_chat(message, session_id)",
            "→ nat_mcp_server: HTTP POST → NAT_BASE_URL",
            "→ NAT: ReAct + 도구로 DB 조회",
            "→ respond / error-notify: 한국어 정리 또는 오류 안내",
            "※ 422·파싱 오류 등은 재시도 층에서 흡수 가능",
        ],
    )

    add_bullet_slide(
        prs,
        "구성: nms_alarm_agent",
        [
            "그래프: intake → nat-query → respond (실패 시 오류 안내)",
            "MCP: mcp_servers.json + nat_mcp_server.py --stdio, 도구 nat_chat",
            "재시도: NAT 노드 max_retries (예: 최대 3회)",
            "로그에 민감 정보 남기지 않기",
            "템플릿: hive/examples/templates/nms_alarm_agent/",
        ],
    )

    add_bullet_slide(
        prs,
        "실행 방법 (로컬)",
        [
            "NAT: nat serve --config_file configs/config.yml --host 0.0.0.0 --port 8080",
            "환경: NAT_BASE_URL → http://127.0.0.1:8080",
            "Hive: hive/quickstart.sh",
            "경로: agent.json · mcp_servers.json ↔ nat_mcp_server.py",
            "※ NAT 지연 시 타임아웃·재시도 값 함께 조정",
        ],
    )

    add_bullet_slide(
        prs,
        "발표에서 말할 핵심",
        [
            "Hive = 정해진 그래프 + 노드별 LLM·도구 (만능 단일 모델 아님)",
            "도메인 데이터·조회는 NAT, Hive는 호출 타이밍·실패 대응",
            "MCP = Hive↔NAT 도구 경계 표준화",
        ],
    )

    add_bullet_slide(
        prs,
        "참고 문서",
        [
            "docs/hive-nat-option2-analysis-and-claude-setup.md",
            "docs/hive-nat-integration-roadmap.md",
            "CLAUDE.md",
            "HTML: docs/presentations/hive-nat-nms-agent-overview.html",
            "생성: 2026-04-13",
        ],
    )

    total = len(prs.slides)
    for slide in prs.slides:
        style_slide_surface(slide, prs)

    apply_korean_font(prs)
    apply_text_theme(prs)

    for i, slide in enumerate(prs.slides, start=1):
        add_slide_footer(slide, prs, i, total)

    prs.save(out)
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
