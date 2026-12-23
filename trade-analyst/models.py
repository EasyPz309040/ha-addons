"""The authoritative shape of data crossing the streamHub boundary from
xWeb's Model.Core. Cross-checked against xWeb's own OpenAPI doc
(generated from a dev run of Services.API after xWeb retyped
the trade analyst routes from bare IResult to
Results<Ok<MarketWorkflowResult>, ProblemHttpResult> and added
GET /saxo/AuthStatus - both were IResult-typed or missing entirely
before, which is why every field here used to be hand-transcribed from
Model.Core's C# source instead of generated) - not a raw
datamodel-code-generator drop-in, because two things it produces aren't
right for this file's actual job:

- It only sees REST's camelCase - every field here instead validates
  BOTH casings via AliasChoices, since the hub broadcasts the same
  classes via JsonConvert.SerializeObject (Newtonsoft, PascalCase, no
  [JsonProperty] overrides) while REST responses use System.Text.Json's
  default camelCase. Serialization always writes PascalCase - the hub
  is this add-on's primary channel today.
- It renders C# decimal as `float | constr(pattern=...)` (defensive
  precision handling in the OpenAPI schema itself). Pydantic's Decimal
  type already accepts both a JSON number and a numeric string
  natively, so it's the more precise AND simpler choice for financial
  fields - no reason to carry the generator's union verbatim.

Regenerate by re-fetching http://localhost:8080/openapi/v1.json from a
dev run of Services.API and diffing components.schemas against this
file - field names/nullability should track that doc, not the other
way around. The two adjustments above are deliberate and should survive
a regeneration, not get discarded because a fresh generator run doesn't
know about them.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated

from pydantic import AliasChoices, BaseModel, BeforeValidator, ConfigDict, Field


def _parse_dotnet_dt(v):
    """Newtonsoft's UTC DateTime wire format: a trailing Z and up to 7
    fractional-second digits (.NET ticks, 100ns precision) - one more
    digit than Python's datetime parsing tolerates. Truncate to
    microseconds rather than assume a fixed precision, same approach
    ui.py's own _parse_dotnet_dt already uses for this exact quirk.
    Only applies to hub-format strings (System.Text.Json's REST output
    already round-trips through Pydantic's own ISO 8601 parsing fine) -
    a value that's already a datetime (or None) passes through untouched.
    """
    if v is None or isinstance(v, datetime):
        return v
    s = str(v).rstrip("Z")
    if "." in s:
        head, frac = s.split(".", 1)
        s = f"{head}.{frac[:6]}"
    try:
        return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)
    except ValueError:
        return v  # let Pydantic's own datetime parser take a shot (REST/offset-aware ISO)


DotNetDateTime = Annotated[datetime, BeforeValidator(_parse_dotnet_dt)]
OptionalDotNetDateTime = Annotated[datetime | None, BeforeValidator(_parse_dotnet_dt)]


def _dual(pascal: str, camel: str, **kwargs):
    """One field, two wire casings - the hub's PascalCase and REST's
    camelCase both validate; serialization always writes PascalCase
    (the hub is the channel this add-on actually uses today)."""
    return Field(validation_alias=AliasChoices(pascal, camel), serialization_alias=pascal, **kwargs)


class _HubModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")


class SaxoChartSample(_HubModel):
    """One EvalCandles entry. Carries both the plain-OHLC fields (CFDs,
    stocks) and the Bid/Ask variants (FxSpot) - which set is populated
    depends on instrument type, not both together, so every field here
    is optional even though exactly one family will actually be set for
    a given instrument.
    """
    time: DotNetDateTime = _dual("Time", "time")
    open: Decimal | None = _dual("Open", "open", default=None)
    high: Decimal | None = _dual("High", "high", default=None)
    low: Decimal | None = _dual("Low", "low", default=None)
    close: Decimal | None = _dual("Close", "close", default=None)
    open_bid: Decimal | None = _dual("OpenBid", "openBid", default=None)
    open_ask: Decimal | None = _dual("OpenAsk", "openAsk", default=None)
    high_bid: Decimal | None = _dual("HighBid", "highBid", default=None)
    high_ask: Decimal | None = _dual("HighAsk", "highAsk", default=None)
    low_bid: Decimal | None = _dual("LowBid", "lowBid", default=None)
    low_ask: Decimal | None = _dual("LowAsk", "lowAsk", default=None)
    close_bid: Decimal | None = _dual("CloseBid", "closeBid", default=None)
    close_ask: Decimal | None = _dual("CloseAsk", "closeAsk", default=None)
    volume: Decimal | None = _dual("Volume", "volume", default=None)
    sma50: Decimal | None = _dual("Sma50", "sma50", default=None)
    sma200: Decimal | None = _dual("Sma200", "sma200", default=None)


class CandlePattern(_HubModel):
    """One candle pattern the agent found (Model.Core's CandlePattern)."""
    type: str | None = _dual("Type", "type", default=None)  # CandleClose|CandleRejection|BreakOfStructure|FailedBreakout|Engulfing|PinBar|InsideBar|Doji|Star
    timeframe: str | None = _dual("Timeframe", "timeframe", default=None)  # FiveMinute|Hourly|Daily
    direction: str | None = _dual("Direction", "direction", default=None)  # Bullish|Bearish
    level: Decimal | None = _dual("Level", "level", default=None)
    at: str | None = _dual("At", "at", default=None)
    note: str | None = _dual("Note", "note", default=None)


class KeyLevel(_HubModel):
    """One price level the agent found (Model.Core's KeyLevel)."""
    price: Decimal | None = _dual("Price", "price", default=None)
    role: str | None = _dual("Role", "role", default=None)  # Support|Resistance|LongTrigger|ShortTrigger|Target|Invalidation|MovingAverage|PreviousDay|RangeEdge
    timeframe: str | None = _dual("Timeframe", "timeframe", default=None)
    label: str | None = _dual("Label", "label", default=None)
    description: str | None = _dual("Description", "description", default=None)


class MarketSignalAnalysis(_HubModel):
    """What the market-analyst agent produced for one run (Model.Core's
    MarketSignalAnalysis): the structured answer, present when the agent's
    reply validated against the schema xWeb sent. Enums arrive as strings."""
    bias: str | None = _dual("Bias", "bias", default=None)  # Bullish|Bearish|Neutral
    confidence: str | None = _dual("Confidence", "confidence", default=None)  # Low|Medium|High
    confidence_reason: str | None = _dual("ConfidenceReason", "confidenceReason", default=None)
    driver: str | None = _dual("Driver", "driver", default=None)
    risk: str | None = _dual("Risk", "risk", default=None)
    trend_5m: str | None = _dual("Trend5m", "trend5m", default=None)  # Up|Down|Mixed
    trend_1h: str | None = _dual("Trend1h", "trend1h", default=None)
    trend_1d: str | None = _dual("Trend1d", "trend1d", default=None)
    timeframes_agree: bool | None = _dual("TimeframesAgree", "timeframesAgree", default=None)
    # Uptrend|Downtrend|Range|UptrendBroken|DowntrendBroken (the daily market structure)
    structure: str | None = _dual("Structure", "structure", default=None)
    structure_conflict: str | None = _dual("StructureConflict", "structureConflict", default=None)
    key_levels: list[KeyLevel] | None = _dual("KeyLevels", "keyLevels", default=None)
    patterns: list[CandlePattern] | None = _dual("Patterns", "patterns", default=None)
    notes: str | None = _dual("Notes", "notes", default=None)


class MarketSignalEntry(_HubModel):
    """MarketWorkflowResult.Signal - populated only on an Analysis result."""
    date: DotNetDateTime = _dual("Date", "date")
    question: str | None = _dual("Question", "question", default=None)
    answer: str | None = _dual("Answer", "answer", default=None)
    symbols: list[str] | None = _dual("Symbols", "symbols", default=None)
    # None on rows from before structured output, or when the reply did not validate (answer holds the raw text)
    analysis: MarketSignalAnalysis | None = _dual("Analysis", "analysis", default=None)


class TriggerMetrics(_HubModel):
    current_price: Decimal = _dual("CurrentPrice", "currentPrice")
    current_volatility_percent: Decimal = _dual("CurrentVolatilityPercent", "currentVolatilityPercent")
    baseline_price: Decimal = _dual("BaselinePrice", "baselinePrice")
    baseline_volatility: Decimal = _dual("BaselineVolatility", "baselineVolatility")
    price_move_percent: Decimal = _dual("PriceMovePercent", "priceMovePercent")
    volatility_move_percent: Decimal = _dual("VolatilityMovePercent", "volatilityMovePercent")
    avg_volatility_percent: Decimal = _dual("AvgVolatilityPercent", "avgVolatilityPercent")
    avg_volume: Decimal | None = _dual("AvgVolume", "avgVolume", default=None)
    triggered: bool = _dual("Triggered", "triggered")
    reasons: list[str] | None = _dual("Reasons", "reasons", default=None)
    price_move_threshold_percent: Decimal = _dual("PriceMoveThresholdPercent", "priceMoveThresholdPercent")
    volatility_threshold_percent: Decimal = _dual("VolatilityThresholdPercent", "volatilityThresholdPercent")
    # non-null only on the tick that (re)set the baseline
    new_baseline_price: Decimal | None = _dual("NewBaselinePrice", "newBaselinePrice", default=None)
    new_baseline_volatility: Decimal | None = _dual("NewBaselineVolatility", "newBaselineVolatility", default=None)


class Candle(_HubModel):
    """One bar of a CandleSeries: bid/ask already folded to mid by xWeb."""
    time: DotNetDateTime = _dual("Time", "time")
    open: Decimal | None = _dual("Open", "open", default=None)
    high: Decimal | None = _dual("High", "high", default=None)
    low: Decimal | None = _dual("Low", "low", default=None)
    close: Decimal | None = _dual("Close", "close", default=None)
    volume: Decimal | None = _dual("Volume", "volume", default=None)


class CandleSeries(_HubModel):
    """The candles of one instrument on one timeframe (Daily|Hourly|FiveMinute)."""
    symbol: str = _dual("Symbol", "symbol")
    timeframe: str = _dual("Timeframe", "timeframe")
    candles: list[Candle] = _dual("Candles", "candles", default_factory=list)


class MarketWorkflowResult(_HubModel):
    """The Result of a stored row (TradeAnalysisResultRow), and the response
    of POST /trade-analysis/RunCheck and POST /trade-analysis/Analyze.
    Field presence varies by status (see each field's comment) - mirrors
    Model.Core's own reference types being un-null-annotated, a runtime
    contract on xWeb's side too, not just here.
    """
    status: str = _dual("Status", "status")  # Checked|Analysed|Failed (stored); Running|SaxoAuthRequired|MarketClosed (answers only)
    run_at: DotNetDateTime = _dual("RunAt", "runAt")
    public_login_url: str | None = _dual("PublicLoginUrl", "publicLoginUrl", default=None)  # present every tick
    next_retry_after: OptionalDotNetDateTime = _dual("NextRetryAfter", "nextRetryAfter", default=None)
    metrics: TriggerMetrics | None = _dual("Metrics", "metrics", default=None)
    is_market_open: bool | None = _dual("IsMarketOpen", "isMarketOpen", default=None)  # Preview-only
    # One series per timeframe (Daily, Hourly, FiveMinute); the stream and list rows carry only the 5-minute one
    candles: list[CandleSeries] | None = _dual("Candles", "candles", default=None)
    user_content: str | None = _dual("UserContent", "userContent", default=None)  # Analysed only, full row only
    error: str | None = _dual("Error", "error", default=None)  # Failed only
    signal: MarketSignalEntry | None = _dual("Signal", "signal", default=None)  # Analysis-only
    input_tokens: int | None = _dual("InputTokens", "inputTokens", default=None)  # Analysis-only
    output_tokens: int | None = _dual("OutputTokens", "outputTokens", default=None)  # Analysis-only
    model: str | None = _dual("Model", "model", default=None)  # Analysis-only
    schema_version: int | None = _dual("SchemaVersion", "schemaVersion", default=None)  # Analysis-only
    parse_status: str | None = _dual("ParseStatus", "parseStatus", default=None)  # Analysis-only: Parsed|Unparsed
    run_id: str | None = _dual("RunId", "runId", default=None)  # Analysis-only: claude-agent's run id


class TradeAnalysisResultRow(_HubModel):
    """One stored row: GET /trade-analysis/GetResults's element type and the
    tradeanalysis.tradeanalysisresultrow topic's payload, in the same camelCase System.Text.Json
    shape. id is the cursor for ?afterId= catch-up and the de-duplication key
    between a live append and rows already fetched over REST. status is
    Checked|Analysed|Failed, origin Workflow|RunNow|AdHoc, workflow_id null
    for an ad hoc run.
    """
    id: int = _dual("Id", "id")
    workflow_id: int | None = _dual("WorkflowId", "workflowId", default=None)
    symbol: str = _dual("Symbol", "symbol")
    run_at: DotNetDateTime = _dual("RunAt", "runAt")
    origin: str = _dual("Origin", "origin")
    status: str = _dual("Status", "status")
    triggered: bool | None = _dual("Triggered", "triggered", default=None)
    environment: str = _dual("Environment", "environment")
    result: MarketWorkflowResult | None = _dual("Result", "result", default=None)


class SaxoAuthStatus(_HubModel):
    """saxoapi.saxoauthstatus's payload, and GET /saxo/AuthStatus's REST
    response (added specifically to make this class OpenAPI-visible -
    xWeb commit 03106a1). updated_at/refresh_token_expires_at were
    missing from this add-on's own field usage entirely until generated
    against the real schema - exactly the kind of drift this file exists
    to catch; neither is consumed yet, but both are declared so a future
    caller gets real validation instead of a fresh dict.get() call site.
    """
    updated_at: OptionalDotNetDateTime = _dual("UpdatedAt", "updatedAt", default=None)
    authenticated: bool = _dual("Authenticated", "authenticated")
    refresh_token_expires_at: OptionalDotNetDateTime = _dual(
        "RefreshTokenExpiresAt", "refreshTokenExpiresAt", default=None)
    public_login_url: str | None = _dual("PublicLoginUrl", "publicLoginUrl", default=None)
