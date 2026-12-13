"""JD Lens 화면 (F8). 실행: streamlit run src/app.py

한 페이지: 입력 폼 → 도구 호출 로그(실시간) → 리포트 → Markdown 내려받기.
이력서 텍스트는 세션 메모리에만 두고 파일로 저장하지 않는다 (D15).
"""
from __future__ import annotations

import streamlit as st
from dotenv import load_dotenv

from jdlens.agent import AgentEvent, AgentRun, prepare_posting, run_agent
from jdlens.models import HOURS_PER_WEEK, PREP_SCOPES, ToolError
from jdlens.report import header, sections, to_markdown
from jdlens.tools import attachments

load_dotenv()

STAGE_LABELS = {"준비": "준비", "A": "단계 A · 분석", "B": "단계 B · 진단·제안", "완료": "완료"}
DEFAULT_PREP_WEEKS = 2  # 포폴 제안을 끄면 쓰이지 않는다
KIND_ICONS = {"tool_call": "🔧", "tool_result": "✅", "web_search": "🔎", "verify": "🧪", "note": "ℹ️", "error": "⚠️"}


def event_line(event: AgentEvent) -> str:
    icon = KIND_ICONS.get(event.kind, "•")
    detail = f" — {event.detail}" if event.detail else ""
    return f"{icon} [{STAGE_LABELS.get(event.stage, event.stage)}] `{event.name}`{detail}"


def friendly_api_error(exc: Exception) -> str:
    """Claude API 오류를 쉬운 말로 바꾼다. SDK가 없으면 일반 오류로 본다."""
    try:
        import anthropic
    except ImportError:
        return f"실행 중 오류가 났습니다: {type(exc).__name__}"
    if isinstance(exc, anthropic.AuthenticationError):
        return "Claude API 인증에 실패했습니다. `.env`의 ANTHROPIC_API_KEY를 확인해 주세요."
    if isinstance(exc, anthropic.RateLimitError):
        return "요청이 많아 잠시 막혔습니다. 조금 뒤에 다시 시도해 주세요."
    if isinstance(exc, anthropic.APIStatusError):
        return f"Claude API가 오류를 돌려줬습니다 (HTTP {exc.status_code})."
    if isinstance(exc, anthropic.APIConnectionError):
        return "Claude API에 연결하지 못했습니다. 네트워크를 확인해 주세요."
    return f"실행 중 오류가 났습니다: {type(exc).__name__}"


def output_choices() -> dict:
    """폼 밖에 둔다: 체크하면 바로 화면이 바뀌어 준비 기간 입력이 보였다 숨었다 한다 (D35)."""
    st.subheader("1. 보고 싶은 결과")
    st.caption("'이 공고만의 신호'는 항상 나옵니다. 고른 것이 적을수록 빠르고 비용이 적게 듭니다.")
    include_trends = st.checkbox("회사의 최근 동향 (웹 검색, 최근 6개월)", value=True)
    include_proposals = st.checkbox("포트폴리오 제안 (2~3개 선택지, 가장 오래 걸림)", value=False)
    return dict(include_trends=include_trends, include_proposals=include_proposals)


def input_form(choices: dict) -> dict | None:
    with st.form("input"):
        st.subheader("2. 공고")
        url = st.text_input("채용공고 URL", placeholder="https://…")
        with st.expander("공고 텍스트 직접 붙여넣기", expanded=st.session_state.get("paste_open", False)):
            st.caption("URL로 가져오지 못하는 공고는 여기에 본문을 붙여넣으세요. 붙여넣은 텍스트가 있으면 이것을 씁니다.")
            posting_text = st.text_area("공고 텍스트", height=200, label_visibility="collapsed")

        prep_weeks = DEFAULT_PREP_WEEKS
        if choices["include_proposals"]:  # 준비 기간은 포폴 제안의 규모에만 쓰인다
            prep_weeks = st.radio(
                "준비 기간 (포트폴리오 제안의 규모를 정합니다)", list(PREP_SCOPES), index=1, horizontal=True,
                format_func=lambda w: f"{w}주",
            )
            st.caption(f"주당 약 {HOURS_PER_WEEK}시간을 쓴다고 가정합니다. "
                       + " · ".join(f"**{w}주**: {d}" for w, d in PREP_SCOPES.items()))

        st.subheader("3. (선택) 내 자료")
        st.caption("넣으면 신호별로 증명됨 / 일부 / 없음을 진단합니다. 전화번호·이메일은 가려지고, 아무것도 저장하지 않습니다.")
        materials = st.text_area("이력서·포트폴리오 설명 붙여넣기", height=140)
        files = st.file_uploader("파일 첨부 (txt, md, pdf · 여러 개 가능)", type=["txt", "md", "pdf"],
                                 accept_multiple_files=True)
        github = st.text_area("GitHub 저장소 링크 (한 줄에 하나, 최대 5개 · 공개 저장소의 설명과 README를 읽습니다)",
                              height=80, placeholder="https://github.com/아이디/저장소")
        with_rewrites = st.checkbox("이력서 문장 고쳐 쓰기도 받기 (실험 기능)", value=False)
        submitted = st.form_submit_button("분석하기", type="primary")
    if not submitted:
        return None
    return dict(url=url.strip() or None, text=posting_text, prep_weeks=prep_weeks, materials=materials,
                files=files or [], github=github, with_rewrites=with_rewrites, **choices)


def gather_materials(inputs: dict) -> tuple[str | None, list[str]]:
    """붙여넣기·파일·GitHub 링크를 하나의 자료로 합친다. (자료, 문제 목록)을 돌려준다."""
    sources: list[tuple[str, str]] = []
    problems: list[str] = []
    if inputs["materials"].strip():
        sources.append(("붙여넣은 자료", inputs["materials"]))
    for upload in inputs["files"]:
        text = attachments.read_upload(upload.name, upload.getvalue())
        if isinstance(text, ToolError):
            problems.append(text.error)
        else:
            sources.append((upload.name, text))
    repos = attachments.parse_github_links(inputs["github"])
    if isinstance(repos, ToolError):
        problems.append(repos.error)
        repos = []
    if repos:
        with attachments.default_github_client() as client:
            for owner, repo in repos:
                text = attachments.fetch_github_repo(owner, repo, client)
                if isinstance(text, ToolError):
                    problems.append(text.error)
                else:
                    sources.append((f"GitHub {owner}/{repo}", text))
    return (attachments.combine_materials(sources) or None), problems


def run(inputs: dict) -> AgentRun | None:
    posting = prepare_posting(url=inputs["url"], text=inputs["text"])
    if isinstance(posting, ToolError):
        st.session_state["paste_open"] = True
        st.error(f"공고를 가져오지 못했습니다: {posting.error}")
        st.info("위의 '공고 텍스트 직접 붙여넣기'에 공고 본문을 붙여넣고 다시 분석해 주세요.")
        return None
    materials, problems = gather_materials(inputs)
    for problem in problems:
        st.warning(f"자료 하나를 읽지 못해 빼고 진행합니다: {problem}")

    with st.status("에이전트가 일하고 있습니다…", expanded=True) as status:
        log = st.container()
        lines: list[str] = []

        def on_event(event: AgentEvent) -> None:
            lines.append(event_line(event))
            log.markdown(event_line(event))

        try:
            result = run_agent(
                posting,
                prep_weeks=inputs["prep_weeks"],
                materials_text=materials,
                on_event=on_event,
                with_rewrites=inputs["with_rewrites"],
                include_trends=inputs["include_trends"],
                include_proposals=inputs["include_proposals"],
            )
        except Exception as exc:  # noqa: BLE001 — 화면에는 쉬운 말로만 보여 준다
            status.update(label="실행하지 못했습니다", state="error")
            st.error(friendly_api_error(exc) + " 잠시 뒤 '분석하기'를 다시 눌러 주세요.")
            return None
        state = "complete" if result.report and not result.error else "error"
        status.update(label=f"도구 호출 로그 ({len(lines)}건)", state=state, expanded=False)
    st.session_state["paste_open"] = False
    return result


def show_report(result: AgentRun, show_log: bool) -> None:
    if show_log and result.events:  # 내려받기 등으로 다시 그릴 때도 로그를 남긴다
        with st.expander(f"도구 호출 로그 ({len(result.events)}건)", expanded=False):
            st.markdown("\n\n".join(event_line(e) for e in result.events))
    if result.error:
        st.warning(result.error)
    report = result.report
    if report is None:
        return
    st.header("결과 리포트")
    st.markdown(header(report))
    for section in sections(report):
        if section.folded:
            with st.expander(section.title, expanded=False):
                st.markdown(section.body)
        else:
            st.subheader(section.title)
            st.markdown(section.body)
    if result.usage.requests:
        st.caption(f"이번 실행: {result.usage.summary(result.model)}")
    st.download_button(
        "Markdown으로 내려받기",
        data=to_markdown(report).encode("utf-8"),
        file_name=f"jd-lens-{report.as_of.isoformat()}.md",
        mime="text/markdown",
    )


def main() -> None:
    st.set_page_config(page_title="JD Lens", page_icon="🔍", layout="centered")
    st.title("JD Lens")
    st.caption("채용공고에서 흔한 문장은 걸러내고, 이 공고만의 신호를 원문 근거와 함께 보여 줍니다.")

    inputs = input_form(output_choices())
    if inputs:
        st.session_state["result"] = run(inputs)
    result = st.session_state.get("result")
    if result:
        show_report(result, show_log=not inputs)


main()
