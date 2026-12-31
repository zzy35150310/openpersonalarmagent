"""用纯代码生成 OPA 标志与动态角色（SVG），不使用 AI 图片。

几何取自设计稿（128×128 视图）：
  圆环中心 (64,64)，外半径 58，线宽 15 → 中线半径 50.5；
  缺口在下端 -30° 到上端 -63°（右上方），紫点圆心在 -46.5°、距中心 57.9、半径 11.1；
  胶囊眼 10.5×27.2，微笑 25 宽弧线。
输出：
  1) apps/server/opaa/static/opa-mark.svg      静态标志（自带渐变定义）
  2) apps/server/opaa/static/opa-character.svg 动态角色（自带渐变定义与样式）
  3) /tmp/opa-character-inline.svg.html 片段  供 index.html 内联（渐变引用页面全局 defs）
"""
from __future__ import annotations

from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "apps/server/opaa/static"

INK = "#23212E"
DOT = "#8F59EC"

DEFS = f"""<defs>
    <linearGradient id="opaRing" x1="24" y1="14" x2="118" y2="118" gradientUnits="userSpaceOnUse">
      <stop offset="0" stop-color="{INK}"/><stop offset=".62" stop-color="{INK}"/><stop offset=".70" stop-color="{INK}"/><stop offset=".76" stop-color="#2A2147"/><stop offset=".79" stop-color="#35255E"/><stop offset=".82" stop-color="#4A2E80"/><stop offset=".88" stop-color="#6B43C4"/><stop offset="1" stop-color="#8E5AEC"/>
    </linearGradient>
    <linearGradient id="opaDot" x1="93" y1="11" x2="115" y2="33" gradientUnits="userSpaceOnUse">
      <stop offset="0" stop-color="#9C66F2"/><stop offset="1" stop-color="#8752E6"/>
    </linearGradient>
  </defs>"""

RING = '<path class="ring" d="M107.73 38.75A50.5 50.5 0 1 1 86.93 19" stroke="url(#opaRing)" stroke-width="15"/>'

MARK = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" fill="none">
  <!-- OPA 标志：断环 + 嵌入切口节点的表情。纯代码绘制，无位图。 -->
  {DEFS}
  {RING}
  <path d="M55.1 78.3Q64 85.2 72.9 78.3" stroke="{INK}" stroke-width="5.6" stroke-linecap="round"/>
  <g fill="{INK}"><rect x="38.75" y="53.7" width="10.5" height="18.6" rx="5.25"/><rect x="78.75" y="53.7" width="10.5" height="18.6" rx="5.25"/></g>
  <circle cx="103.86" cy="22" r="11.1" fill="url(#opaDot)"/>
</svg>
"""

MOUTHS = f"""    <path class="mouth-smile" d="M55.1 78.3Q64 85.2 72.9 78.3" stroke="var(--opa-ink,{INK})" stroke-width="5.6" stroke-linecap="round"/>
    <path class="mouth-laugh alt" d="M56.6 77.4Q64 84.4 71.4 77.4" stroke="var(--opa-ink,{INK})" stroke-width="4.6" stroke-linecap="round"/>
    <path class="mouth-flat alt" d="M58 82.6H70" stroke="var(--opa-ink,{INK})" stroke-width="4.8" stroke-linecap="round"/>
    <circle class="mouth-o alt" cx="64" cy="80.6" r="2.7" fill="var(--opa-ink,{INK})"/>
    <path class="mouth-sleep alt" d="M59 80.4H69" stroke="var(--opa-ink,{INK})" stroke-width="4.2" stroke-linecap="round"/>"""

EYES = f"""    <g class="eyes-pill" fill="var(--opa-ink,{INK})"><rect x="38.75" y="53.7" width="10.5" height="18.6" rx="5.25"/><rect x="78.75" y="53.7" width="10.5" height="18.6" rx="5.25"/></g>
    <g class="eyes-laugh alt" stroke="var(--opa-ink,{INK})" stroke-width="4.8" stroke-linecap="round" fill="none"><path d="M38.2 66.4Q44 57.2 49.8 66.4"/><path d="M78.2 66.4Q84 57.2 89.8 66.4"/></g>
    <g class="eyes-wink alt"><path d="M40 57.8L48.8 63L40 68.2" stroke="var(--opa-ink,{INK})" stroke-width="4.8" stroke-linecap="round" stroke-linejoin="round" fill="none"/><rect x="78.75" y="53.7" width="10.5" height="18.6" rx="5.25" fill="var(--opa-ink,{INK})"/></g>
    <g class="eyes-angry alt"><path d="M37.8 54.8L50.4 61.4M90.2 54.8L77.6 61.4" stroke="var(--opa-ink,{INK})" stroke-width="4.5" stroke-linecap="round" fill="none"/><rect x="39.9" y="62.8" width="9" height="13.6" rx="4.5" fill="var(--opa-ink,{INK})"/><rect x="79.1" y="62.8" width="9" height="13.6" rx="4.5" fill="var(--opa-ink,{INK})"/></g>
    <g class="eyes-cool alt" fill="var(--opa-ink,{INK})"><rect x="34.8" y="54.6" width="25.4" height="15.8" rx="7.4"/><rect x="67.8" y="54.6" width="25.4" height="15.8" rx="7.4"/><path d="M60.2 60.6Q64 57.6 67.8 60.6" stroke="var(--opa-ink,{INK})" stroke-width="4" fill="none" stroke-linecap="round"/></g>
    <g class="eyes-sleepy alt" stroke="var(--opa-ink,{INK})" stroke-width="4.4" stroke-linecap="round" fill="none"><path d="M38.6 61.6Q44 67.8 49.4 61.6"/><path d="M78.6 61.6Q84 67.8 89.4 61.6"/></g>"""

CHAR_STYLE = """<style>
    .opa-character{overflow:visible}
    .opa-character .body{transform-origin:64px 64px;animation:opaBreathe 4.2s ease-in-out infinite}
    .opa-character .eyes-pill rect{transform-box:fill-box;transform-origin:center;animation:opaBlink 5.6s infinite}
    .opa-character .alt{display:none}
    .opa-character.thinking .body{animation:opaPonder 2.8s ease-in-out infinite}
    .opa-character.thinking .eyes-pill{animation:opaLookUp 2.8s ease-in-out infinite;transform-box:fill-box;transform-origin:center}
    .opa-character.thinking .mouth-smile{display:none}
    .opa-character.thinking .mouth-o{display:block}
    .opa-character.thinking .bubbles{display:block}
    .opa-character.thinking .bubbles circle{animation:opaThought 1.6s ease-in-out infinite}
    .opa-character.thinking .bubbles circle:last-child{animation-delay:.32s}
    .opa-character.thinking .ripple{display:block;animation:opaRipple 1.9s ease-out infinite}
    .opa-character.working .body{animation:opaWork .92s ease-in-out infinite}
    .opa-character.working .eyes-pill rect{animation:opaFocus .92s ease-in-out infinite}
    .opa-character.working .spinner{display:block;animation:opaSpin 1.05s linear infinite;transform-origin:64px 64px}
    .opa-character.happy .body{animation:opaCheer .5s ease-in-out 2}
    .opa-character.happy .eyes-pill,.opa-character.happy .mouth-smile{display:none}
    .opa-character.happy .eyes-laugh,.opa-character.happy .mouth-laugh{display:block}
    .opa-character.wink .eyes-pill{display:none}
    .opa-character.wink .eyes-wink{display:block}
    .opa-character.wink .node{animation:opaPop .5s ease-out}
    .opa-character.angry .body{animation:opaShake .26s ease-in-out 3}
    .opa-character.angry .eyes-pill,.opa-character.angry .mouth-smile{display:none}
    .opa-character.angry .eyes-angry,.opa-character.angry .mouth-flat{display:block}
    .opa-character.cool .eyes-pill{display:none}
    .opa-character.cool .eyes-cool{display:block}
    .opa-character.sleepy .body{animation:opaBreathe 6s ease-in-out infinite}
    .opa-character.sleepy .eyes-pill,.opa-character.sleepy .mouth-smile{display:none}
    .opa-character.sleepy .eyes-sleepy,.opa-character.sleepy .mouth-sleep{display:block}
    .opa-character.sleepy .zzz{display:block;animation:opaZzz 2.6s ease-in-out infinite}
    .opa-character .ripple,.opa-character .spinner{transform-box:view-box;transform-origin:64px 64px}
    .opa-character .ripple{transform-origin:103.86px 22px}
    .opa-character .zzz{transform-box:fill-box;transform-origin:center}
    @keyframes opaBreathe{0%,100%{transform:translateY(0)}50%{transform:translateY(-1.6px)}}
    @keyframes opaBlink{0%,43%,47%,100%{transform:scaleY(1)}45%{transform:scaleY(.1)}}
    @keyframes opaPonder{0%,100%{transform:rotate(0) translateY(0)}50%{transform:rotate(-4deg) translateY(-1.5px)}}
    @keyframes opaLookUp{0%,100%{transform:translate(0,0)}50%{transform:translate(1.4px,-2.8px)}}
    @keyframes opaThought{0%,100%{opacity:.25;transform:translateY(1.6px) scale(.85)}50%{opacity:1;transform:translateY(-1.4px) scale(1)}}
    @keyframes opaRipple{0%{opacity:.6;transform:scale(1)}100%{opacity:0;transform:scale(1.9)}}
    @keyframes opaWork{0%,100%{transform:translateX(-1.3px) rotate(-2.2deg)}50%{transform:translateX(1.3px) rotate(2.2deg)}}
    @keyframes opaFocus{0%,100%{transform:scaleY(1)}50%{transform:scaleY(.78)}}
    @keyframes opaSpin{to{transform:rotate(360deg)}}
    @keyframes opaCheer{0%,100%{transform:translateY(0) scale(1)}45%{transform:translateY(-4px) scale(1.03)}}
    @keyframes opaShake{0%,100%{transform:rotate(0)}25%{transform:rotate(-3.2deg)}75%{transform:rotate(3.2deg)}}
    @keyframes opaPop{0%{transform:scale(1)}45%{transform:scale(1.28)}100%{transform:scale(1)}}
    @keyframes opaZzz{0%,100%{opacity:.45;transform:translateY(1px)}50%{opacity:1;transform:translateY(-1.2px)}}
    @media(prefers-reduced-motion:reduce){.opa-character *{animation:none!important}}
  </style>"""

CHAR_BODY = f"""  <g class="body">
    {RING}
{MOUTHS}
{EYES}
    <g class="zzz alt" fill="none" stroke="url(#opaDot)" stroke-linecap="round" stroke-linejoin="round"><path d="M109.5 13.5h6.2l-6.2 6.2h6.2" stroke-width="2.3"/><path d="M117 3.8h7l-7 7h7" stroke-width="2.8"/></g>
    <g class="bubbles alt" fill="url(#opaDot)"><circle cx="113.6" cy="11.4" r="2.2"/><circle cx="120" cy="5.8" r="1.5"/></g>
    <circle class="ripple alt" cx="103.86" cy="22" r="11.1" fill="none" stroke="url(#opaDot)" stroke-width="2.4"/>
    <circle class="spinner alt" cx="64" cy="64" r="61.8" fill="none" stroke="url(#opaDot)" stroke-width="3" stroke-linecap="round" stroke-dasharray="16 84" pathLength="100"/>
    <g class="node"><circle cx="103.86" cy="22" r="11.1" fill="url(#opaDot)"/></g>
  </g>"""


def character(include_defs: bool) -> str:
    defs = f"\n  {DEFS}" if include_defs else ""
    return f"""<svg class="opa-character" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" fill="none" aria-label="OPA">{defs}
  {CHAR_STYLE}
{CHAR_BODY}
</svg>"""


def main() -> None:
    STATIC.mkdir(parents=True, exist_ok=True)
    (STATIC / "opa-mark.svg").write_text(MARK, encoding="utf-8")
    (STATIC / "opa-character.svg").write_text(character(True), encoding="utf-8")
    Path("/tmp/opa-character-inline.html").write_text(character(False), encoding="utf-8")
    Path("/tmp/opa-defs.html").write_text(f'<svg width="0" height="0" style="position:absolute;pointer-events:none" aria-hidden="true" focusable="false">{DEFS}</svg>', encoding="utf-8")
    print("brand svg written")


if __name__ == "__main__":
    main()
