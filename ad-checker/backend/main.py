from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional
import base64
import hashlib
import hmac
import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dotenv import load_dotenv
load_dotenv()
import time
import httpx
import opencc
import google.generativeai as genai
import numpy as np
from allowed_phrases import is_allowed_phrase, prompt_examples
from rules import detect_violations, applicable_groups, CATEGORY_NAMES

app = FastAPI(title="廣告文案品質檢測系統 API", version="1.1.0")

# CORS 允許清單改用環境變數設定，避免之後修改這個檔案的其他部分時
# 不小心又把正式前端網域蓋掉（這已經發生過兩次）。
# CORS_ALLOWED_ORIGINS 用逗號分隔多個網域；沒設定時使用下面這組預設值。
_default_cors_origins = (
    "http://localhost:5173,"
    "http://127.0.0.1:5173,"
    "https://adchecker.onrender.com,"
    "https://g15-frontend.onrender.com,"
    "https://sharebuy.onrender.com"
)
CORS_ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.getenv("CORS_ALLOWED_ORIGINS", _default_cors_origins).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
# Gemini 中繼站（見 gemini-relay/）：Render 新加坡送出的 Gemini 請求會被 Google 以
# 「User location is not supported」拒絕，所以改經由部署在美國的中繼站轉送。
# 有設定時，GEMINI_API_KEY 要填中繼站的 RELAY_SECRET，真正的 Gemini 金鑰只放在中繼站。
# 只填主機名稱，例如 sharebuy-gemini-relay.vercel.app（不要加 https://）
GEMINI_API_ENDPOINT = os.getenv("GEMINI_API_ENDPOINT", "").strip().removeprefix("https://").rstrip("/")
if GEMINI_API_KEY:
    if GEMINI_API_ENDPOINT:
        # 中繼站只轉 REST，不支援 gRPC
        genai.configure(api_key=GEMINI_API_KEY, transport="rest",
                        client_options={"api_endpoint": GEMINI_API_ENDPOINT})
    else:
        genai.configure(api_key=GEMINI_API_KEY)

NGROK_ENDPOINT = os.getenv("NGROK_ENDPOINT", "")  # e.g. https://xxxx.ngrok-free.dev/api/generate
QWEN_MODEL = os.getenv("QWEN_MODEL", "qwen2.5:7b-instruct-q4_K_M")

# s2twp：簡體 → 繁體，並轉換成台灣慣用詞（軟件→軟體、信息→資訊 等）
# 對已經是繁體的輸入（例如 TAIDE）基本上不會有作用，安全可以一律套用
_s2twp = opencc.OpenCC("s2twp")

EMBED_MODEL = "models/gemini-embedding-001"
EMBED_TIMEOUT_SECONDS = 8
MAX_ALTERNATIVES_TO_CHECK = 3
# 文案每一句查一次；長文案逐句排隊會很慢，同時查
EMBED_MAX_WORKERS = 8
CASE_INDEX_PATH = os.path.join(os.path.dirname(__file__), "case_index.json")

# ---------------------------------------------------------------------------
# RAG：真實判決/函釋案例檢索
# 服務啟動時載入一次（case_index.json 是離線用 build_case_index.py 產生的），
# 之後每次請求只做向量相似度計算，不會重新呼叫 embedding API。
# ---------------------------------------------------------------------------
_case_bank = []          # list of case dict（不含 embedding，用來回傳內容）
_case_vectors = None     # numpy array, shape (N, D)
_case_categories = []    # list[str]，跟 _case_bank 對齊，用來篩選類別

if os.path.exists(CASE_INDEX_PATH) and GEMINI_API_KEY:
    try:
        with open(CASE_INDEX_PATH, encoding="utf-8") as f:
            raw = json.load(f)
        _case_bank = [{k: v for k, v in c.items() if k != "embedding"} for c in raw]
        _case_categories = [c["category"] for c in raw]
        _case_vectors = np.array([c["embedding"] for c in raw], dtype=np.float32)
        # 預先做 L2 normalize，之後算 cosine similarity 只需要做內積
        norms = np.linalg.norm(_case_vectors, axis=1, keepdims=True)
        norms[norms == 0] = 1e-8
        _case_vectors = _case_vectors / norms
        print(f"已載入 {len(_case_bank)} 筆實務案例索引")
    except Exception as e:
        print(f"案例索引載入失敗，將不使用 RAG 檢索: {e}")


def _embed_query(text):
    result = genai.embed_content(
        model=EMBED_MODEL,
        content=text,
        task_type="RETRIEVAL_QUERY",
        request_options={"retry": None, "timeout": EMBED_TIMEOUT_SECONDS},
    )
    vec = np.array(result["embedding"], dtype=np.float32)
    return vec / (np.linalg.norm(vec) + 1e-8)


def retrieve_similar_cases(text, category, top_k=5):
    """依語意相似度，從真實判決/函釋案例中找出跟目前文案最相關的幾筆，
    只在同一個產品類別內比對（食品文案不會比對到藥品案例）。

    文案通常一句話裡包含好幾個不同的宣稱（例如同時有時效宣稱、體感變化、
    排他宣稱），如果整段文字只轉一個 embedding 去查，向量會被字數多的主題
    「拉走」，少數的主張（例如短短一句「業界唯一」）訊號會被稀釋掉，導致
    查不到對應案例。因此改成把文案拆成一句一句分別查，各自找出最相關的
    案例後再合併、去重，確保每個獨立主張都有機會撈到對應的真實案例。"""
    if _case_vectors is None or not GEMINI_API_KEY:
        return []

    # 用常見中文標點拆句，並濾掉空字串/太短的殘留片段
    clauses = [c.strip() for c in re.split(r"[，。！？；、\n]", text) if len(c.strip()) >= 2]
    if not clauses:
        clauses = [text]

    # 同一類別的候選案例先篩出來，避免每個子句都重算一次篩選
    category_idx = [i for i in range(len(_case_bank)) if _case_categories[i] == category]
    if not category_idx:
        return []
    category_vectors = _case_vectors[category_idx]

    scored = {}  # case 在 _case_bank 中的 index -> 目前看過的最高相似度
    def embed_clause(clause):
        try:
            return _embed_query(clause)
        except Exception as e:
            print(f"查詢 embedding 失敗（子句：{clause[:20]}...），略過: {e}")
            return None

    with ThreadPoolExecutor(max_workers=EMBED_MAX_WORKERS) as pool:
        query_vectors = list(pool.map(embed_clause, clauses))

    for query_vec in query_vectors:
        if query_vec is None:
            continue

        sims = category_vectors @ query_vec
        # 每個子句只取最相關的 1-2 筆，避免同一句話霸佔掉所有名額
        top_local = np.argsort(sims)[::-1][:2]
        for local_i in top_local:
            global_i = category_idx[local_i]
            sim = float(sims[local_i])
            if global_i not in scored or sim > scored[global_i]:
                scored[global_i] = sim

    ranked = sorted(scored.items(), key=lambda x: x[1], reverse=True)
    return [_case_bank[i] for i, _ in ranked[:top_k]]


class AnalyzeRequest(BaseModel):
    text: str
    category: str


# ---------------------------------------------------------------------------
# KOC 平台的檢測通行證（見 backend/api/views/ai_check.py 的 sign_ai_check_token）
# KOC 必須先在平台同意免責條款，平台後端才會發通行證；瀏覽器帶著通行證
# （X-AiCheck-Token header）直接呼叫這裡。
# 有設定 AI_CHECK_SHARED_SECRET 時一律要求有效通行證；沒設定時不檢查
# （本機開發、或單獨使用 ad-checker 自己的前端時）。
# ---------------------------------------------------------------------------
AI_CHECK_SHARED_SECRET = os.getenv("AI_CHECK_SHARED_SECRET", "")
MAX_ANALYZE_TEXT_LENGTH = 5000


def verify_ai_check_token(token):
    """驗證通過回傳 payload（dict），否則丟 HTTPException。"""
    if not token or "." not in token:
        raise HTTPException(status_code=401, detail="請先在平台同意 AI 文案檢測使用條款")
    body, signature = token.rsplit(".", 1)
    expected = hmac.new(AI_CHECK_SHARED_SECRET.encode(), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(status_code=401, detail="檢測通行證無效，請重新整理頁面後再試")
    try:
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except Exception:
        raise HTTPException(status_code=401, detail="檢測通行證無效，請重新整理頁面後再試")
    if int(payload.get("exp", 0)) < time.time():
        raise HTTPException(status_code=401, detail="檢測通行證已過期，請再按一次檢測")
    return payload


class Violation(BaseModel):
    word: str
    label: str
    severity: str
    group: str
    law_ref: str = ""


class GrayArea(BaseModel):
    phrase: str
    label: str
    reason: str
    law_ref: str = ""
    severity: str = "gray"
    medical: bool = False


class AIAnalysis(BaseModel):
    overall_assessment: str
    semantic_risks: list[str]
    suggestions: list[str]
    compliant_alternatives: list[str]
    ai_enabled: bool = True


class AnalyzeResponse(BaseModel):
    score: int
    risk_level: str
    category: str
    violations: list[Violation]
    gray_areas: list[GrayArea]
    ai_analysis: Optional[AIAnalysis]
    highlighted_segments: list[dict]
    danger_count: int
    warning_count: int
    gray_count: int
    semantic_count: int = 0


def calc_score(violations, gray_areas):
    danger = sum(1 for v in violations if v["severity"] == "danger")
    warning = sum(1 for v in violations if v["severity"] == "warning")
    gray = len(gray_areas)
    return max(0, 100 - danger * 18 - warning * 8 - gray * 5)


# 不得宣稱醫療效能的產品類別（醫療效能的罰鍰是 60 萬元起，比一般誇大重很多）
MEDICAL_CLAIM_BANNED_CATEGORIES = {"food", "cosmetic", "other"}


def get_risk_level(violations, gray_areas, semantic_risks=()):
    """
    風險等級看「最嚴重的發現」，不看分數：廣告違規不是累積到一定數量才算，一句就可能被罰。
    LLM 標出涉及醫療效能的片段算高風險；其他語意風險先算中度，避免誤報直接變成高風險。
    """
    if any(v["severity"] == "danger" for v in violations):
        return "high"
    if any(g.get("medical") for g in gray_areas):
        return "high"
    if violations or semantic_risks:
        return "medium"
    if gray_areas:
        return "low"
    return "none"


def build_highlighted_segments(text, violations, gray_areas):
    marked = [None] * len(text)

    sorted_v = sorted(violations, key=lambda v: len(v["word"]), reverse=True)
    for v in sorted_v:
        word = v["word"]
        start = 0
        while True:
            idx = text.find(word, start)
            if idx == -1:
                break
            for i in range(idx, idx + len(word)):
                if marked[i] is None:
                    marked[i] = v["severity"]
            start = idx + 1

    for ga in sorted(gray_areas, key=lambda g: len(g.get("phrase", "")), reverse=True):
        phrase = ga.get("phrase", "")
        if not phrase:
            continue
        start = 0
        while True:
            idx = text.find(phrase, start)
            if idx == -1:
                break
            for i in range(idx, idx + len(phrase)):
                if marked[i] is None:
                    marked[i] = "gray"
            start = idx + 1

    segments = []
    i = 0
    while i < len(text):
        if marked[i] is None:
            j = i
            while j < len(text) and marked[j] is None:
                j += 1
            segments.append({"text": text[i:j], "type": "normal"})
            i = j
        else:
            sev = marked[i]
            j = i
            while j < len(text) and marked[j] == sev:
                j += 1
            segments.append({"text": text[i:j], "type": sev})
            i = j
    return segments


def build_compliance_prompt(text, violations, category, retrieved_cases=None):
    cat_name = CATEGORY_NAMES.get(category, "食品")
    allowed_examples = prompt_examples(category) or "（這個類別沒有通用的允許清單，依法規判斷）"
    violation_summary = (
        f"規則引擎已偵測到的明確違規詞：{'、'.join(v['word'] for v in violations)}"
        if violations else "規則引擎未偵測到明確違規詞。"
    )

    cases_block = ""
    if retrieved_cases:
        case_lines = []
        for c in retrieved_cases:
            summary = c["summary"][:300]  # 避免單筆過長把 prompt 撐爆
            case_lines.append(f"・（{c['type']}，{c['date']}）{summary}")
        cases_block = (
            "\n【相關實務案例參考（真實判決／函釋，非本次待審文案）】\n"
            "以下是過去實際認定違規的判決或函釋摘要，供你判斷本次文案時參考類似的認定標準與法條引用方式，"
            "不代表待審文案內容跟這些案例相同：\n"
            + "\n".join(case_lines) + "\n"
        )

    prompt = f"""你是台灣衛生福利部食品藥物管理署的廣告法規合規專家，精通《食品安全衛生管理法》《化粧品衛生安全管理法》《醫療器材管理法》《藥事法》及相關認定準則。

目前審查的產品類別為「{cat_name}」，請務必僅依「{cat_name}」適用的法規來判斷。
（注意：藥品與醫療器材經核准後得宣稱療效，食品與化粧品則完全不得宣稱醫療效能。）

【待審文案】
{text}

【規則引擎結果（僅供參考）】
{violation_summary}
{cases_block}
你的任務分三部分：
1. semantic_risks：找出語意層級「明確違規」的問題（即使規則引擎沒抓到字面詞）。
2. gray_areas：判讀「灰色地帶」。這些不是固定禁用詞，而是需要靠語意與舉證可能性判斷的踩線說法，例如「1瓶抵12瓶」這類無法舉證的誇大數字、「業界唯一」這類排他宣稱、「7天有感」這類時效宣稱，以及暗示預防、改善、治療疾病或改變身體結構的說法（例如暗示瘦身、改善血糖、長出頭髮）。同一句話裡也可以同時有規則引擎抓到的違規詞，請針對不同片段分別標註。
3. suggestions / compliant_alternatives：提供修改方向與合規替代詞句。

【不要標為 gray_areas 的內容】
- 法規明列通常可以使用的說法，以及加上一般強調語的同義說法。{cat_name}的例子：{allowed_examples}。
- 一般使用經驗與感受：使用多久、在什麼時候用、口味、香味、質地、好不好用、喜不喜歡。
- 客觀事實：容量、成分含量、價格、包裝、產地、使用方式。
- 購買行為：回購、推薦給朋友、家人也喜歡吃。
只有當片段宣稱或暗示生理、療效、身體結構的改變，而且超出上面的允許範圍時，才列為 gray_areas。
如果你的判斷理由是「雖然是允許的說法，但仍需注意……」，代表它不是灰色地帶，請不要列出。

【medical 欄位】片段宣稱或暗示能預防、減輕、改善或治療疾病、症狀、檢查數值時填 true，例如改善血糖、三高、肝指數、過敏、掉髮、痘痘、失眠；只是一般感受或外觀描述時填 false。
沒有踩線的片段時，gray_areas 就是空陣列 []，這是正常結果，不需要為了找出問題而硬標。

【極重要規則】gray_areas 裡的 "phrase" 欄位，一定要是直接從上面【待審文案】中逐字複製出來的一小段真實文字，長度通常 2 到 15 個字。絕對禁止把下面 JSON 範例格式裡的說明文字（例如「從文案中擷取的原始片段」這幾個字）當作答案抄進去，那只是欄位說明，不是範例答案。如果你在文案裡找不到任何值得標記的片段，就把 gray_areas 設為空陣列 []，不要硬湊。

舉例一：如果【待審文案】是「本產品三天有感，喝完腰圍小一圈」，正確的 gray_areas 應該長這樣：
[
  {{"phrase": "三天有感", "label": "時效宣稱", "reason": "缺乏具體實驗數據佐證，屬於誇大時效宣稱", "law_ref": "食安法第28條第1項"}},
  {{"phrase": "喝完腰圍小一圈", "label": "暗示改變身體外觀", "reason": "暗示瘦身，涉及改變身體外觀的功能", "law_ref": "食安法第28條第1項"}}
]

舉例三：如果【待審文案】是「每天早上一杯，精神旺盛，味道是淡淡的茶香，已經回購第二罐」，正確的 gray_areas 是 []：精神旺盛是食品通常可使用的說法，其他是口味和購買經驗。

舉例二：如果【待審文案】是「1瓶抵12瓶效果，業界唯一獨家配方，用過都說有感」，正確的 gray_areas 應該長這樣：
[
  {{"phrase": "1瓶抵12瓶效果", "label": "誇大數字宣稱", "reason": "以無法舉證的倍數效果誇大功效", "law_ref": "食安法第28條第1項"}},
  {{"phrase": "業界唯一獨家配方", "label": "排他宣稱", "reason": "宣稱獨家但無法舉證，涉及不實比較", "law_ref": "食安法第28條第1項"}},
  {{"phrase": "用過都說有感", "label": "見證宣稱", "reason": "以他人使用經驗暗示效果，屬於見證式宣稱，易誤導消費者", "law_ref": "食安法第28條第1項"}}
]

請僅以 JSON 回覆（不要任何其他文字、不要 markdown、不要重複輸出範例內容）：
{{
  "overall_assessment": "整體評估（2-3句話）",
  "semantic_risks": ["明確違規的語意風險1", "語意風險2"],
  "gray_areas": [
    {{
      "phrase": "（從【待審文案】逐字複製的真實片段）",
      "label": "風險類型（如：誇大數字宣稱／排他宣稱／時效宣稱／暗示療效／見證宣稱）",
      "reason": "為何屬於灰色地帶、有何開罰風險",
      "law_ref": "相關法規條文",
      "medical": false
    }}
  ],
  "suggestions": ["具體修改建議1", "修改建議2", "修改建議3"],
  "compliant_alternatives": ["合規替代詞句1", "合規替代詞句2"]
}}"""
    return prompt


# Gemini 模型依序嘗試，(模型名稱, 單次呼叫最多等幾秒)。
# 用環境變數 GEMINI_MODELS 可以換模型，例如 "gemini-3.5-flash:30,gemini-3.1-flash-lite:15"。
# 一般的檢測約 13 秒（3.5-flash）或 3 秒（flash-lite），等待上限不用抓太寬：
# 以前每個模型等 60～100 秒，前面的模型壞掉時使用者要白等好幾分鐘。
DEFAULT_GEMINI_MODELS = "gemini-3.5-flash:30,gemini-3.1-flash-lite:15,gemini-flash-lite-latest:15"
# 一次呼叫（含換模型）的總時間上限，超過就放棄，/api/analyze 會退回只用規則比對
GEMINI_TOTAL_BUDGET_SECONDS = 60
GEMINI_MIN_ATTEMPT_SECONDS = 3
# 模型失敗後多久不再試，避免每個請求都重新等一次已知壞掉的模型
GEMINI_COOLDOWN_SECONDS = {
    "ResourceExhausted": 300,  # 429 額度用完
    "NotFound": 3600,  # 404 模型已下架
    "PermissionDenied": 3600,
    "ServiceUnavailable": 60,  # 503 服務忙碌
    "DeadlineExceeded": 60,  # 逾時
}
GEMINI_DEFAULT_COOLDOWN_SECONDS = 30

_gemini_blocked_until = {}  # 模型名稱 -> 這個時間之前先不試（time.monotonic）
_gemini_lock = threading.Lock()


def _parse_gemini_models(value):
    models = []
    for item in value.split(","):
        name, _, seconds = item.strip().partition(":")
        if name:
            models.append((name, int(seconds) if seconds.isdigit() else 30))
    return models


GEMINI_MODELS = _parse_gemini_models(os.getenv("GEMINI_MODELS", DEFAULT_GEMINI_MODELS))


def _block_gemini_model(model_name, error):
    cooldown = GEMINI_COOLDOWN_SECONDS.get(type(error).__name__, GEMINI_DEFAULT_COOLDOWN_SECONDS)
    with _gemini_lock:
        _gemini_blocked_until[model_name] = time.monotonic() + cooldown


def _usable_gemini_models():
    now = time.monotonic()
    with _gemini_lock:
        usable = [model for model in GEMINI_MODELS if _gemini_blocked_until.get(model[0], 0) <= now]
    # 全部都在冷卻時還是試最後一個（最輕量、最不容易失敗），不要完全不呼叫
    return usable or GEMINI_MODELS[-1:]


def call_gemini(prompt):
    """
    呼叫 Gemini。SDK 內建的自動重試要關掉（retry=None）：
    它遇到 429 額度用完／503 服務忙碌時會默默重試好幾分鐘都不回報，
    使用者看到的就是檢測一直轉圈圈。關掉後失敗會立刻知道，改用下一個模型；
    失敗的模型會冷卻一段時間，全部都失敗就把最後的錯誤往上拋，
    /api/analyze 會退回只用規則比對的結果。
    """
    if not GEMINI_API_KEY:
        return None

    deadline = time.monotonic() + GEMINI_TOTAL_BUDGET_SECONDS
    last_error = None
    for model_name, timeout_seconds in _usable_gemini_models():
        remaining = deadline - time.monotonic()
        if remaining < GEMINI_MIN_ATTEMPT_SECONDS:
            break
        started = time.time()
        try:
            response = genai.GenerativeModel(model_name).generate_content(
                prompt,
                # 0 才能讓同一篇文案每次結果盡量一致；換到備援模型時結果仍可能不同
                generation_config={"temperature": 0},
                request_options={"retry": None, "timeout": min(timeout_seconds, remaining)},
            )
            print(f"[Gemini] {model_name} 回應成功，耗時 {time.time() - started:.1f} 秒")
            return response.text
        except Exception as e:
            last_error = e
            _block_gemini_model(model_name, e)
            print(
                f"[Gemini] {model_name} 失敗（{time.time() - started:.1f} 秒）："
                f"{type(e).__name__}: {str(e)[:200]}"
            )
    raise last_error or TimeoutError("Gemini 超過總時間上限")


def call_taide(prompt):
    if not NGROK_ENDPOINT:
        return None

    # /api/generate 是純文字接龍模式；TAIDE 微調時用的是對話格式，
    # 改用 /api/chat（同一個 ngrok/Ollama 服務，換個路徑）通常指令遵循度較好。
    chat_endpoint = NGROK_ENDPOINT.rsplit("/api/", 1)[0] + "/api/chat"

    system_msg = (
        "你是台灣衛生福利部食品藥物管理署的廣告法規合規專家。"
        "請務必只回覆合法的 JSON，不要有任何其他文字、不要 markdown 標記、不要重複輸出範例內容。"
    )

    # 桌機/ngrok tunnel 可能斷線或跑得比較慢，timeout 抓寬一點
    with httpx.Client(timeout=60.0) as client:
        resp = client.post(
            chat_endpoint,
            json={
                "model": QWEN_MODEL,
                "messages": [
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": prompt},
                ],
                "stream": False,
                "format": "json",
                "options": {"temperature": 0.1},
            },
        )
        resp.raise_for_status()
        raw = resp.json().get("message", {}).get("content", "")
        # Qwen 等非繁中優化模型常會回簡體，這裡統一轉繁體＋台灣慣用詞
        return _s2twp.convert(raw)


def _alternative_passes(alternative, category):
    """用和正式檢測完全相同的流程檢查替代句，檢查失敗也當作沒通過"""
    if detect_violations(alternative, category):
        return False
    try:
        ai_result, gray_areas = call_llm(alternative, [], category, verify_alternatives=False)
    except Exception as e:
        print(f"替代句檢查失敗，不顯示這句: {type(e).__name__}")
        return False
    return bool(ai_result) and not gray_areas and not any(
        risk.strip() for risk in ai_result.get("semantic_risks", [])
    )


def keep_passing_alternatives(alternatives, category):
    """
    只留下自己檢測得過的替代句，否則 KOC 照著建議改，貼回來又被標出來。
    這裡是逐句單獨檢查，放回文章後前後文不同，仍可能被標出，畫面要說明。
    """
    candidates = [item.strip() for item in alternatives if item.strip()][:MAX_ALTERNATIVES_TO_CHECK]
    if not candidates:
        return []
    with ThreadPoolExecutor(max_workers=MAX_ALTERNATIVES_TO_CHECK) as pool:
        results = list(pool.map(lambda item: _alternative_passes(item, category), candidates))
    return [item for item, passed in zip(candidates, results) if passed]


def call_llm(text, violations, category, verify_alternatives=True):
    if not NGROK_ENDPOINT and not GEMINI_API_KEY:
        return None, []

    retrieved_cases = retrieve_similar_cases(text, category, top_k=4)
    print(f"[RAG] 檢索到 {len(retrieved_cases)} 筆相關案例:")
    for c in retrieved_cases:
        print(f"  - ({c['type']}, {c['date']}) {c['summary'][:60]}...")
    prompt = build_compliance_prompt(text, violations, category, retrieved_cases)

    raw = None
    if NGROK_ENDPOINT:
        try:
            raw = call_taide(prompt)
        except Exception as e:
            # TAIDE（桌機／tunnel）打不通時，退回 Gemini 當備援；沒設 Gemini key 就直接往上拋
            print(f"TAIDE call failed, falling back to Gemini: {e}")
            if not GEMINI_API_KEY:
                raise
    if raw is None:
        raw = call_gemini(prompt)
    if raw is None:
        return None, []

    clean = raw.replace("```json", "").replace("```", "").strip()
    # strict=False：輕量模型常在字串裡直接換行，內容其實沒問題
    parsed = json.loads(clean, strict=False)

    gray_areas = []
    for ga in parsed.get("gray_areas", []):
        phrase = (ga.get("phrase") or "").strip().strip("「」\"'")
        # 防呆：小模型（如 TAIDE）有時會把範例說明文字當成答案吐出來，
        # 這裡驗證 phrase 是否真的是原文的一部分，不是的話直接捨棄，
        # 避免在畫面上出現「從文案中擷取的原始片段」這種假資料。
        if not phrase or phrase not in text:
            continue
        # 法規明列可以使用的說法：模型常常承認「雖然允許但仍需注意」還是標出來，由程式直接排除。
        # 命中禁用詞的不放行
        if not detect_violations(phrase, category) and is_allowed_phrase(phrase, category):
            continue
        gray_areas.append({
            "phrase": phrase,
            "label": ga.get("label", "灰色地帶"),
            "reason": ga.get("reason", ""),
            "law_ref": ga.get("law_ref", ""),
            "severity": "gray",
            # 食品、化粧品不得宣稱醫療效能，涉及的話直接算高風險；藥品、醫療器材經核准可以宣稱
            "medical": category in MEDICAL_CLAIM_BANNED_CATEGORIES and ga.get("medical") is True,
        })

    ai_dict = {
        "overall_assessment": parsed.get("overall_assessment", ""),
        "semantic_risks": parsed.get("semantic_risks", []),
        "suggestions": parsed.get("suggestions", []),
        "compliant_alternatives": (
            keep_passing_alternatives(parsed.get("compliant_alternatives", []), category)
            if verify_alternatives else parsed.get("compliant_alternatives", [])
        ),
        "ai_enabled": True,
    }
    return ai_dict, gray_areas


@app.get("/")
def root():
    return {"message": "廣告文案品質檢測系統 API", "version": "1.1.0"}


@app.get("/health")
def health():
    return {
        "status": "ok",
        "ai_enabled": bool(NGROK_ENDPOINT or GEMINI_API_KEY),
        "ai_provider": "qwen" if NGROK_ENDPOINT else ("gemini" if GEMINI_API_KEY else None),
        "gemini_via_relay": bool(GEMINI_API_ENDPOINT),
    }


@app.get("/api/rules/{category}")
def rules_for_category(category: str):
    if category not in CATEGORY_NAMES:
        raise HTTPException(status_code=400, detail="無效的產品類別")
    return {"category": category, "groups": applicable_groups(category)}


@app.post("/api/analyze", response_model=AnalyzeResponse)
def analyze(req: AnalyzeRequest, x_aicheck_token: Optional[str] = Header(default=None)):
    if AI_CHECK_SHARED_SECRET:
        payload = verify_ai_check_token(x_aicheck_token)
        # 商品廣告類別以平台發的通行證為準，不信任前端送來的值
        req.category = payload.get("c") or req.category
        if len(req.text) > MAX_ANALYZE_TEXT_LENGTH:
            raise HTTPException(status_code=400, detail=f"文案長度請在 {MAX_ANALYZE_TEXT_LENGTH} 字以內")
    if not req.text.strip():
        raise HTTPException(status_code=400, detail="文案內容不得為空")
    if req.category not in CATEGORY_NAMES:
        raise HTTPException(status_code=400, detail="無效的產品類別")

    violations = detect_violations(req.text, req.category)

    ai_result = None
    gray_areas = []
    try:
        ai_dict, gray_areas = call_llm(req.text, violations, req.category)
        if ai_dict:
            ai_result = AIAnalysis(**ai_dict)
    except Exception as e:
        print(f"AI analysis error: {e}")
        gray_areas = []

    score = calc_score(violations, gray_areas)
    semantic_risks = [risk for risk in (ai_result.semantic_risks if ai_result else []) if risk.strip()]
    risk_level = get_risk_level(violations, gray_areas, semantic_risks)
    # AI 沒完成時只剩關鍵字比對，抓不到見證、暗示這類違規，不能顯示成「沒有風險」
    if risk_level == "none" and ai_result is None:
        risk_level = "unverified"
    segments = build_highlighted_segments(req.text, violations, gray_areas)

    return AnalyzeResponse(
        score=score,
        risk_level=risk_level,
        category=req.category,
        violations=[Violation(**v) for v in violations],
        gray_areas=[GrayArea(**ga) for ga in gray_areas],
        ai_analysis=ai_result,
        highlighted_segments=segments,
        danger_count=sum(1 for v in violations if v["severity"] == "danger"),
        warning_count=sum(1 for v in violations if v["severity"] == "warning"),
        gray_count=len(gray_areas),
        semantic_count=len(semantic_risks),
    )
