import { api } from "./api";

/* EN | 中文 (Simplified). The screens are written in English; in Chinese mode every piece of text on the page is
   swapped for its Chinese version from zh.json as it appears (including text from the server), so new screens only
   need their strings added there. Typed-in values, client names, codes and amounts are never touched.
   The choice is kept on this device (localStorage "lang"). */
let DICT: Record<string, string> = {};             // loaded only in Chinese mode
const KEY = "lang";
export type Lang = "en" | "zh";
export const lang = (): Lang => { try { return localStorage.getItem(KEY) === "zh" ? "zh" : "en"; } catch { return "en"; } };
export async function setLang(l: Lang) {
  try { localStorage.setItem(KEY, l); } catch { /* ignore */ }
  try { if (localStorage.getItem("access")) await api("/me/language", { body: { language: l } }); } catch { /* ignore */ }
  location.reload();
}

/* After sign-in: a device with no choice yet takes the person's saved language; a choice made on the sign-in page is
   saved to the account (it decides the language of notifications and PDFs). */
export function syncLang(me: any) {
  if (!me?.language) return;
  let local: string | null = null;
  try { local = localStorage.getItem(KEY); } catch { /* ignore */ }
  if (!local) { if (me.language === "zh") { try { localStorage.setItem(KEY, "zh"); } catch { /* ignore */ } location.reload(); } return; }
  if (local !== me.language) api("/me/language", { body: { language: local } }).catch(() => {});
}

/* Text made of a fixed phrase plus a number or name: "3 sessions left" → "剩余 3 次疗程". */
const PATTERNS: [RegExp, string][] = [
  [/^Good morning, (.+)$/, "早上好，$1"], [/^Good afternoon, (.+)$/, "下午好，$1"], [/^Good evening, (.+)$/, "晚上好，$1"],
  [/^Hi (.+), you have (\d+) clients? today$/, "$1 您好，您今天有 $2 位客户"],
  [/^Late (\d+) min$/, "迟到 $1 分钟"], [/^Late (.+)$/, "迟到 $1"], [/^Left (.+) early$/, "早退 $1"],
  [/^(\d+) min$/, "$1 分钟"], [/^(\d+) mins?$/, "$1 分钟"], [/^(\d+) users?$/, "$1 位用户"], [/^(\d+) transactions?$/, "$1 笔交易"],
  [/^(\d+) lines?$/, "$1 行"], [/^(\d+) clients?$/, "$1 位客户"], [/^(\d+) staff$/, "$1 位员工"], [/^(\d+) days?$/, "$1 天"],
  [/^(\d+) sessions? left$/, "剩余 $1 次疗程"], [/^(\d+) items?$/, "$1 项"], [/^(\d+) bookings?$/, "$1 个预约"],
  [/^of (\d+) days left$/, "（共 $1 天）剩余"], [/^Target (RM [\d,.]+)$/, "目标 $1"], [/^Service points ([\d.]+)$/, "服务积分 $1"],
  [/^Send to LHDN \((\d+) documents?\)$/, "发送至 LHDN（$1 份文件）"], [/^To pay \((\d+)\)$/, "待付款（$1）"],
  [/^Owed from old system \((\d+)\)$/, "旧系统欠款（$1）"], [/^Sold at (.+)$/, "在 $1 销售"], [/^Not sold at (.+)$/, "未在 $1 销售"],
  [/^Clocked in at (\S+)$/, "$1 上班打卡"], [/^Clocked out at (\S+)$/, "$1 下班打卡"], [/^Who is booked at (.+)\.$/, "$1 的预约情况。"],
  [/^(.+) — previous-system history$/, "$1 — 旧系统记录"], [/^Select (.+)$/, "选择 $1"], [/^Extra hours \((.+) h\)$/, "额外工时（$1 小时）"],
  [/^\(sample\) (.+)$/, "（示例）$1"], [/^due (.+)$/, "到期 $1"], [/^(\d+) paid$/, "$1 已付"], [/^(\d+) now$/, "现在 $1"], [/^(\d+) of (\d+)$/, "$1 / $2"], [/^(\d+) of (\d+) sessions left$/, "剩余 $1 / $2 次疗程"],
  [/^Hi (.+)$/, "$1 您好"], [/^(\d+)h (\d+)m$/, "$1 小时 $2 分"], [/^(\d+)h$/, "$1 小时"], [/^(\d+)m$/, "$1 分"], [/^· (.+)$/, "· $1"], [/^\+ (RM [\d,.]+) on packages$/, "+ 配套 $1"], [/^· (\d+) paid$/, "· $1 已付"], [/^· (\d+) now$/, "· 现在 $1"],
  [/^(.+): the EPF member number and the MyKad number are both missing\.$/, "$1：缺少 EPF 会员号码和 MyKad 号码。"],
  [/^(.+): the MyKad or SOCSO foreign worker number is missing\.$/, "$1：缺少 MyKad 或 SOCSO 外籍工人号码。"],
  [/^(.+): the MyKad number and the passport number are both missing\.$/, "$1：缺少 MyKad 号码和护照号码。"],
  [/^(.+): the income tax number is missing\.$/, "$1：缺少所得税号码。"],
  [/^(.+): the (.+) is missing(.*)\.$/, "$1：缺少$2$3。"],
  [/^KWSP i-Akaun \(Employer\) → Contribution → choose (.+) \(the month after the wages\) → Upload file \(TXT\)\.$/, "KWSP i-Akaun（雇主）→ 缴款 → 选择 $1（工资月份的下一个月）→ 上传文件（TXT）。"],
  [/^ASSIST portal → Contribution → upload the text file for (.+)\.$/, "ASSIST 门户 → 缴款 → 上传 $1 的文本文件。"],
  [/^e-PCB Plus \/ e-Data PCB → upload the text file for (.+)\.$/, "e-PCB Plus / e-Data PCB → 上传 $1 的文本文件。"],
  [/^Turn on location to clock in: (.+)$/, "请开启定位以上班打卡：$1"],
];
export function addPatterns(p: [RegExp, string][]) { PATTERNS.push(...p); }

const SEP = /( · | — | – |: )/;
function one(s: string): string | null {
  if (DICT[s] !== undefined) return DICT[s];
  for (const [re, to] of PATTERNS) { const m = s.match(re); if (m) return to.replace(/\$(\d)/g, (_, i) => trPart(m[Number(i)] || "")); }
  // with / without trailing punctuation, ellipsis or colon
  const m = s.match(/^(.*?)([:：.…!?)]+)$/);
  if (m && DICT[m[1]] !== undefined) return DICT[m[1]] + m[2].replace(":", "：");
  for (const end of [":", ".", "…"]) if (DICT[s + end] !== undefined) return DICT[s + end].replace(/[：:。.…]$/, "");
  return null;
}
function trPart(p: string): string { return one(p.trim()) ?? p; }

export function tr(text: string): string | null {
  const lead = text.match(/^\s*/)![0], tail = text.match(/\s*$/)![0];
  const s = text.trim().replace(/\s+/g, " ");
  if (!s || !/[A-Za-z]{2}/.test(s)) return null;
  const hit = one(s);
  if (hit !== null) return lead + hit + tail;
  // phrases joined by " · ", " — ", ": " …: translate the parts we know, keep the rest (names, codes, amounts)
  // several sentences: only when every sentence is known
  const sentences = s.match(/[^.!?。]+[.!?。]+(\s|$)/g);
  if (sentences && sentences.length > 1 && sentences.join("").trim() === s) {
    const t = sentences.map((x) => one(x.trim()));
    if (t.every((x) => x !== null)) return lead + t.join("") + tail;
  }
  if (SEP.test(s)) {
    const parts = s.split(SEP);
    let changed = false;
    const out = parts.map((p, i) => { if (i % 2) return p; const t = one(p.trim()); if (t !== null) { changed = true; return t; } return p; });
    if (changed) return lead + out.join("") + tail;
  }
  return null;
}

const ATTRS = ["placeholder", "title", "aria-label", "alt"];
const SKIP = new Set(["SCRIPT", "STYLE", "TEXTAREA", "CODE", "PRE", "NOSCRIPT"]);
const seen = new WeakMap<Node, string>();          // the Chinese we wrote, so our own change isn't re-translated

function skipEl(el: Element | null): boolean {
  for (let e = el; e; e = e.parentElement) {
    if (SKIP.has(e.tagName) || (e as HTMLElement).isContentEditable || e.hasAttribute?.("data-no-translate")) return true;
  }
  return false;
}
function doText(n: Text) {
  const v = n.nodeValue || "";
  if (seen.get(n) === v) return;
  if (skipEl(n.parentElement)) return;
  // the English plural "s" right after a word we translated ("client" + "s")
  if (/^s\b/.test(v) && /[\u4e00-\u9fff]$/.test(n.previousSibling?.nodeValue || "")) {
    const rest = v.replace(/^s/, ""), out = tr(rest) ?? rest; seen.set(n, out); n.nodeValue = out; return;
  }
  const t = tr(v);
  if (t !== null && t !== v) { seen.set(n, t); n.nodeValue = t; }
}
function doAttrs(el: Element) {
  if (skipEl(el)) return;
  for (const a of ATTRS) {
    const v = el.getAttribute(a);
    if (!v) continue;
    const t = tr(v);
    if (t !== null && t !== v) el.setAttribute(a, t);
  }
  if (el.tagName === "INPUT" && ["button", "submit"].includes((el as HTMLInputElement).type)) {
    const v = (el as HTMLInputElement).value, t = v && tr(v);
    if (t) (el as HTMLInputElement).value = t;
  }
}
function walk(root: Node) {
  if (root.nodeType === 3) { doText(root as Text); return; }
  if (root.nodeType !== 1) return;
  const el = root as Element;
  if (SKIP.has(el.tagName) || el.hasAttribute("data-no-translate")) return;
  doAttrs(el);
  const tw = document.createTreeWalker(el, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
  for (let n = tw.nextNode(); n; n = tw.nextNode()) n.nodeType === 3 ? doText(n as Text) : doAttrs(n as Element);
}

export function startI18n() {
  if (lang() !== "zh") return;
  document.documentElement.lang = "zh-CN";
  const go = () => {
    walk(document.body);
    if (document.title) { const t = tr(document.title); if (t) document.title = t; }
    new MutationObserver((ms) => {
      for (const m of ms) {
        if (m.type === "characterData") doText(m.target as Text);
        else if (m.type === "attributes") doAttrs(m.target as Element);
        else m.addedNodes.forEach(walk);
      }
    }).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRS });
  };
  import("./zh.json").then((m) => { DICT = (m.default || m) as Record<string, string>; document.body ? go() : addEventListener("DOMContentLoaded", go); });
  // alert / confirm text from the screens
  const a = window.alert.bind(window), c = window.confirm.bind(window);
  window.alert = (m?: any) => a(typeof m === "string" ? (tr(m) ?? m) : m);
  window.confirm = (m?: string) => c(typeof m === "string" ? (tr(m) ?? m) : m);
}

/* The EN | 中文 switch. */
export function LangToggle({ dark = false }: { dark?: boolean }) {
  const l = lang();
  const btn = (k: Lang, label: string) => (
    <button type="button" key={k} onClick={() => l !== k && setLang(k)} data-no-translate
      style={{ border: "none", background: l === k ? (dark ? "#fff" : "#2b3238") : "transparent", color: l === k ? (dark ? "#2b3238" : "#fff") : (dark ? "#fff" : "#2b3238"),
        borderRadius: 999, padding: "4px 10px", fontSize: 12, fontWeight: 600, cursor: "pointer" }}>{label}</button>);
  return (
    <span data-no-translate aria-label="Language" style={{ display: "inline-flex", gap: 2, padding: 2, borderRadius: 999,
      border: `1px solid ${dark ? "rgba(255,255,255,.35)" : "#d9cfc8"}`, background: dark ? "transparent" : "#fff" }}>
      {btn("en", "EN")}{btn("zh", "中文")}
    </span>
  );
}
