"""Central settings. Change values here instead of hunting through the code."""

from pathlib import Path

BASE_DIR = Path(__file__).parent

# --- Files ---
SAMPLES_DIR = BASE_DIR / "samples"    # made-up data, committed to git
DATA_DIR = BASE_DIR / "data"          # your own files, git-ignored
SUPPORTED_EXTENSIONS = {".csv", ".xlsx", ".py"}
MAX_PYTHON_BYTES = 5_000_000   # .py files are parsed, never run; a bigger one would be slow to read

# --- Data quality checks ---
# Cells that mean "missing" although something is typed in them (compared in lower case)
PLACEHOLDERS = {"n/a", "na", "n.a.", "-", "--", "?", "null", "none", "nan", "unknown", "missing", "tbd", "#n/a"}
KIND_THRESHOLD = 0.8          # a column is a number/date column if this share of its values reads as one
RARE = 0.05                   # negatives or percentages over 100 are suspicious only if rarer than this
EXTREME_RATIO = 10            # flag values this many times above what's typical for the same kind of row
EXTREME_MAX_SHARE = 0.01      # more than this share of "extremes" means the data is just skewed
FORMULA_SHARE = 0.9           # "revenue = units x price" counts as a rule if this share of rows follow it
# Names that no spelling rule can match. Add your own: every name in a group means the same thing.
ALIASES = [
    {"ksa", "saudi arabia", "kingdom of saudi arabia"},
    {"uae", "united arab emirates", "emirates"},
    {"uk", "united kingdom", "great britain"},
    {"usa", "us", "united states", "united states of america"},
]

# --- Analysis ---
# A pattern is reported only if it's both big enough to matter and very unlikely to be chance.
# MIN_Z = how many standard errors away from "no pattern". It's strict because hundreds of comparisons are made,
# and some would look striking by luck alone. Measured on 30 datasets with a planted shift and 60 shuffled ones:
# 3 invented 20 patterns, 3.5 invented 5, 4 invented none and missed 1 of 30, 4.5 missed 8 of 30.
MIN_Z = 4
SEASON_MIN_Z = 3              # only four quarters are compared, so luck has far fewer chances
MIN_CORRELATION = 0.3         # weaker links are ignored (0 = none, 1 = perfect)
MIN_GROUP_EFFECT = 0.1        # share of the differences that the groups must explain
MIN_SHIFT = 0.3               # a group's share of rows must change by at least 30%
OUTLIER_Z = 5                 # distance from what's typical for the same group, in robust standard deviations

REPORTS_DIR = BASE_DIR / "reports"    # generated reports, git-ignored
# The companion app, for documents (PDF, Word, notes): it finds passages and answers with citations.
KNOWLEDGE_ASSISTANT_URL = "https://ai-knowledge-assistant-vfmmvxyuz9rt6zimr7vznu.streamlit.app/"

# --- AI models ---
# Each choice is (backend, model id). The backend is "ollama" (this computer) or a cloud service from PROVIDERS.
# Free models change often: https://openrouter.ai/models?max_price=0 and https://console.groq.com/docs/models
# The order matters: when the chosen model is busy, the other cloud models are tried in this order.
# Groq comes last: it's fast, but scored 14 of 18 on scripts/evaluate_ask.py (GLM: 18 of 18), and its free plan
# allows only 100 requests a day and about 3 questions a minute. It's the backup when OpenRouter can't answer.
MODEL_CHOICES = {
    "GLM 5.3 · OpenRouter (free)": ("openrouter", "z-ai/glm-5.3:free"),
    "Nemotron 3 Ultra · OpenRouter (free)": ("openrouter", "nvidia/nemotron-3-ultra-550b-a55b:free"),
    "Gemma 4 31B · OpenRouter (free)": ("openrouter", "google/gemma-4-31b-it:free"),
    "GPT-OSS 120B · Groq (free)": ("groq", "openai/gpt-oss-120b"),
    "Llama 3.2 3B · local (private, weaker)": ("ollama", "llama3.2:3b"),
}
DEFAULT_MODEL = "GLM 5.3 · OpenRouter (free)"
SWITCH_WHEN_BUSY = True       # try the other cloud models when the chosen one is busy
BUSY_PAUSE = 120              # seconds before a busy model is tried first again
LLM_TEMPERATURE = 0.0         # the same question should give the same SQL
OLLAMA_HOST = "http://localhost:11434"
LLM_CONTEXT_TOKENS = 8192
# Free cloud services with an OpenAI-style API. Each has its own free key, in .env (or the app's Secrets on
# Streamlit Cloud), and its own limits, so a second service helps when the first one is busy or used up.
# "check" is a page that answers 401 for a wrong key. No credit card on either account means nothing can be charged.
PROVIDERS = {
    "openrouter": {"name": "OpenRouter", "url": "https://openrouter.ai/api/v1", "check": "/key",
                   "key": "OPENROUTER_API_KEY", "example": "sk-or-...", "signup": "https://openrouter.ai/keys"},
    "groq": {"name": "Groq", "url": "https://api.groq.com/openai/v1", "check": "/models",
             "key": "GROQ_API_KEY", "example": "gsk_...", "signup": "https://console.groq.com/keys"},
}
ENV_FILE = BASE_DIR / ".env"

# --- Questions in plain English ---
SQL_ATTEMPTS = 3              # if the SQL fails, the AI sees the error and tries again
SQL_TIMEOUT = 20              # seconds
MAX_RESULT_ROWS = 1000        # rows kept from a query
ROWS_FOR_ANSWER = 30          # rows of the result the AI sees when it words the answer

# --- Management report ---
MAX_KEY_FINDINGS = 6          # the rest are listed briefly
MAX_SUGGESTIONS = 4
