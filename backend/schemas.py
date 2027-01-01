"""Validated API input contracts. Secrets are serialized only by private storage code."""
import re
import warnings
from typing import Annotated, Any, Dict, List, Literal, Optional
from urllib.parse import urlsplit

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, field_validator, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
OptionalIdentifier = Annotated[Optional[Identifier], BeforeValidator(lambda value: None if isinstance(value, str) and not value.strip() else value)]
Priority = Literal['P0', 'P1', 'P2']
JSON_ASSERTION_TYPES = ('string', 'integer', 'number', 'boolean', 'array', 'object', 'null')


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class Entity(Input):
    id: OptionalIdentifier = None
    createdAt: Optional[str] = None
    updatedAt: Optional[str] = None


class SystemInput(Entity):
    name: Text
    code: Text
    owner: str = ''
    description: str = ''
    dependencies: List[Identifier] = Field(default_factory=list)
    # Archived systems keep their domains, capabilities, cases, scenarios and run
    # history, but are hidden from default lists/selectors. Existing records
    # without the field are treated as active.
    archived: bool = False


class DomainInput(Entity):
    name: Text
    systemId: Identifier
    description: str = ''


class ModuleInput(Entity):
    name: Text
    systemId: Identifier
    domainId: OptionalIdentifier = None
    paths: List[str] = Field(default_factory=list)
    dependencies: List[Identifier] = Field(default_factory=list)

    @field_validator('paths')
    @classmethod
    def code_paths_not_urls(cls, value):
        for path in value:
            if '://' in path or path.strip().lower().startswith(('http:', 'https:')):
                raise ValueError('代码路径不能是 URL：请填代码文件路径或前缀（如 services/orders/create.py 或 src/orders/），变更分析按代码路径匹配，URL 无法命中。')
        return value


class EnvironmentInput(Entity):
    name: Text
    systemId: OptionalIdentifier = None
    baseUrl: str = ''
    variables: Dict[str, str] = Field(default_factory=dict)
    secrets: Optional[Dict[str, str]] = None
    deleteSecretKeys: List[str] = Field(default_factory=list)
    # Operator label for the environment change log. This is not authentication.
    actor: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]] = None
    changeLog: List[Any] = Field(default_factory=list, exclude=True)
    secretKeys: List[str] = Field(default_factory=list, exclude=True)

    @field_validator('secrets')
    @classmethod
    def no_reserved_secret_keys(cls, value):
        if value is not None and 'baseUrl' in value:
            raise ValueError('baseUrl is reserved and cannot be an environment secret')
        return value

    @field_validator('baseUrl')
    @classmethod
    def valid_base_url(cls, value):
        if value:
            parsed = urlsplit(value)
            if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError('baseUrl must be an HTTP(S) URL without credentials')
        return value


class RequestInput(Input):
    method: str = 'GET'
    url: str = ''
    headers: Dict[str, str] = Field(default_factory=dict)
    body: str = ''
    timeout: float = Field(default=30, ge=1, le=60)

    @field_validator('method')
    @classmethod
    def valid_method(cls, value):
        value = value.upper()
        if not value or not value.isascii() or not value.isalpha():
            raise ValueError('method must be an HTTP method')
        return value


class PollInput(Input):
    """轮询断言的时间窗：窗口内按间隔重复请求，直到子断言全部通过或超时。

    maxSeconds 上限 300，防止单用例长期占用执行线程；总执行预算在执行器侧
    再叠加单请求超时控制。
    """
    maxSeconds: int = Field(default=10, ge=1, le=300, strict=True)
    intervalSeconds: int = Field(default=1, ge=1, le=60, strict=True)


# 字段名 schema 与 pydantic BaseModel 的弃用方法 .schema() 同名是有意设计：API 契约
# 就叫 schema，pydantic v3 移除该方法后告警自然消失。这里压掉定义时的 UserWarning。
warnings.filterwarnings('ignore', message=r'.*Field name "schema" in "AssertionInput".*')


class AssertionInput(Input):
    type: Literal['status', 'json', 'contains', 'duration', 'eventually', 'schema', 'sql']
    path: Optional[str] = None
    expected: Any = None
    # eq/ne：等于 / 不等于（原语义）；exists / type / in / gte / lte / matches：
    # 存在且非空、JSON 类型、枚举集合、数值边界（≥ / ≤）、正则匹配。新算子让断言
    # 从「值快照」升级为「契约约束」，仍是当前行为的建议，需人工确认后保存。
    op: Literal['eq', 'ne', 'exists', 'type', 'in', 'gte', 'lte', 'matches'] = 'eq'
    # 断言来源标记（如 run:<runId>）：按最近执行响应生成的建议断言保留出处，
    # 供人工确认契约时追溯；不影响断言执行语义。
    source: Optional[Text] = None
    # 轮询断言（eventually）：窗口内按间隔重复请求，直到 poll.assertions 全部通过。
    poll: Optional[PollInput] = None
    assertions: Optional[List['AssertionInput']] = None
    # 契约断言（schema）：内嵌 JSON Schema 子集，或 docId + operationKey 指向
    # OpenAPI 导入存档的成功响应 schema（快照时由后端解析并内嵌）。
    schema: Optional[Dict[str, Any]] = None
    docId: Optional[Identifier] = None
    operationKey: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]] = None
    # 数据库断言（sql）：read-only SELECT 查询，连接取环境密钥 db.<connection>。
    sql: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]] = None
    connection: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)]] = None

    @model_validator(mode='after')
    def op_only_for_json(self):
        if self.op != 'eq' and self.type not in ('json', 'sql'):
            raise ValueError('只有 JSON 断言支持 ne（不等于）比较及 exists/type/in/gte/lte/matches 操作符；数据库断言同样支持。')
        return self

    @model_validator(mode='after')
    def eventually_shape(self):
        if self.type != 'eventually':
            return self
        if not isinstance(self.poll, PollInput):
            raise ValueError('轮询断言必须配置 poll（maxSeconds 最长等待秒数与 intervalSeconds 轮询间隔秒数）。')
        nested = self.assertions or []
        if not 1 <= len(nested) <= 20:
            raise ValueError('轮询断言必须包含 1-20 条子断言（在 poll.assertions 里）。')
        for child in nested:
            if child.type == 'eventually':
                raise ValueError('轮询断言不支持嵌套轮询断言。')
            if child.type == 'schema':
                raise ValueError('轮询断言的子断言暂不支持契约断言，请使用状态码 / JSON / 包含文本断言。')
            if child.expected is None and child.type != 'json':
                raise ValueError('轮询断言的子断言缺少 expected 期望值。')
        return self

    @model_validator(mode='after')
    def schema_shape(self):
        if self.type != 'schema':
            return self
        if not isinstance(self.schema, dict) and not (self.docId and self.operationKey):
            raise ValueError('契约断言需要内嵌 schema（JSON Schema 对象），或同时提供 docId 与 operationKey 指向已导入的 OpenAPI 接口。')
        if isinstance(self.schema, dict):
            from backend.jsonschema_lite import check_schema_spec
            if check_schema_spec(self.schema) is not None:
                raise ValueError('契约断言 schema 无效：本执行器只支持 type / required / properties / items / enum / '
                                 'minimum / maximum / minLength / maxLength / minItems / maxItems / pattern / '
                                 'additionalProperties=false 等核心子集，请检查关键字拼写与嵌套层次。')
        return self

    @model_validator(mode='after')
    def sql_shape(self):
        if self.type != 'sql':
            return self
        from backend.sql_assertion import connection_key, validate_sql
        problem = validate_sql(self.sql)
        if problem:
            raise ValueError(problem)
        if not connection_key(self.connection or ''):
            raise ValueError('数据库断言需要配置连接名（如 demo，对应环境密钥 db.demo；只允许字母、数字、下划线或连字符，最多 60 字符）。')
        return self

    @model_validator(mode='after')
    def new_types_no_expected(self):
        if self.type == 'eventually' and self.expected is not None:
            raise ValueError('轮询断言本身不带 expected；期望值写在子断言里。')
        if self.type == 'schema' and self.expected is not None:
            raise ValueError('契约断言不带 expected；约束写在 schema 里。')
        return self

    @model_validator(mode='after')
    def op_expected_shape(self):
        if self.type not in ('json', 'sql'):
            return self
        expected = self.expected
        if self.op == 'exists' and not isinstance(expected, bool):
            raise ValueError('exists 断言的 expected 必须是 true 或 false。')
        if self.op == 'type' and expected not in JSON_ASSERTION_TYPES:
            raise ValueError('type 断言的 expected 必须是 string / integer / number / boolean / array / object / null 之一。')
        if self.op == 'in':
            if not isinstance(expected, list) or not expected or len(expected) > 50:
                raise ValueError('in 断言的 expected 必须是 1-50 个取值的数组（枚举集合）。')
        if self.op in ('gte', 'lte') and (isinstance(expected, bool) or not isinstance(expected, (int, float))):
            raise ValueError(('gte' if self.op == 'gte' else 'lte') + ' 断言的 expected 必须是数字（边界值）。')
        if self.op == 'matches':
            if not isinstance(expected, str) or not expected or len(expected) > 500:
                raise ValueError('matches 断言的 expected 必须是有效的正则表达式字符串（1-500 字符）。')
            try:
                re.compile(expected)
            except re.error:
                raise ValueError('matches 断言的 expected 必须是有效的正则表达式字符串（1-500 字符）。') from None
        return self

    @model_validator(mode='after')
    def duration_range(self):
        if self.type == 'duration':
            values = self.expected
            if (not isinstance(values, list) or len(values) != 2
                    or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in values)
                    or values[0] < 0 or values[0] > values[1]):
                raise ValueError('耗时断言的 expected 必须是 [最小毫秒, 最大毫秒] 且最小值不大于最大值。')
        return self


class ExtractInput(Input):
    name: Text
    path: str


class SetupStepInput(Input):
    """前置造数 / 后置清理的一步：一个 API 请求 + 可选断言与变量提取。

    setup 失败则该结果标 blocked（不判业务失败，主请求不发起）；teardown
    失败只记日志不改用例结论。extract 提取的变量单向传递：setup → 主请求 → teardown。
    """
    request: RequestInput
    assertions: List[AssertionInput] = Field(default_factory=list)
    extract: List[ExtractInput] = Field(default_factory=list)


SECRET_REFERENCE = re.compile(r'{{\s*[^{}\s][^{}]*?\s*}}')


def sensitive_browser_step(value):
    return value.get('action') == 'fill' and (value.get('sensitive') is True
            or bool(re.search(r'password|passwd', value.get('selector') or '', re.I)))


class BrowserStepInput(Input):
    action: Literal['goto', 'click', 'fill', 'expect_text', 'expect_url']
    selector: Optional[str] = None
    value: Optional[str] = None
    sensitive: bool = False

    @model_validator(mode='after')
    def required_fields(self):
        if self.action in ('click', 'fill') and not self.selector:
            raise ValueError('selector required for click/fill')
        if self.action in ('goto', 'fill', 'expect_text', 'expect_url') and self.value is None:
            raise ValueError('value required for this browser action')
        # The mask is a retain instruction only; the API verifies its original
        # value under the mutation lock and rejects it on creates/new fields.
        if (sensitive_browser_step(self.model_dump()) and self.value != '[REDACTED]'
                and not SECRET_REFERENCE.fullmatch(self.value or '')):
            raise ValueError('Sensitive browser fills require a {{secret}} reference')
        return self


class SkipWhenInput(Input):
    # 环境缺少任一变量时跳过该用例；跳过不是失败，也不计入通过率分母的失败项。
    envMissing: List[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]] = Field(
        default_factory=list, max_length=20)


class DatasetRowInput(Input):
    """数据驱动的一组入参：values 的键是变量名，执行时注入 {{变量名}}。"""
    label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ''
    values: Dict[str, Annotated[str, StringConstraints(max_length=2000)]] = Field(default_factory=dict)


class CaseInput(Entity):
    title: Text
    systemId: Identifier
    moduleId: OptionalIdentifier = None
    type: Literal['API', 'UI', 'UNIT', 'E2E', 'MANUAL'] = 'API'
    priority: Priority = 'P1'
    # 用例责任人（工号 / 姓名，非鉴权身份）：用于过期未校准提醒与后续分派追踪。
    owner: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ''
    requirementKey: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ''
    tags: List[str] = Field(default_factory=list)
    steps: str = ''
    expected: str = ''
    automation: Literal['http', 'postman', 'browser', 'manual'] = 'manual'
    request: RequestInput = Field(default_factory=RequestInput)
    assertions: List[AssertionInput] = Field(default_factory=list)
    extract: List[ExtractInput] = Field(default_factory=list)
    browserSteps: List[BrowserStepInput] = Field(default_factory=list)
    collectionId: OptionalIdentifier = None
    itemId: OptionalIdentifier = None
    skipWhen: Optional[SkipWhenInput] = None
    datasets: List[DatasetRowInput] = Field(default_factory=list, max_length=50)
    # 前置造数 / 后置清理：用例级 API 步骤；快照随用例原文落库，重跑与门禁行为一致。
    setup: List[SetupStepInput] = Field(default_factory=list, max_length=10)
    teardown: List[SetupStepInput] = Field(default_factory=list, max_length=10)
    # flaky 隔离：置为 True 后不再进入 PR 门禁（避免不稳定用例拦合并）；执行与套件不受影响。
    quarantined: bool = False

    @model_validator(mode='after')
    def supported_executor(self):
        if self.type in ('UNIT', 'MANUAL') and self.automation != 'manual':
            raise ValueError('UNIT / MANUAL 尚不支持自动执行，请选择手动验证。')
        if (self.setup or self.teardown) and self.automation not in ('http', 'manual'):
            raise ValueError('前置造数 / 后置清理仅支持 HTTP 执行方式。')
        if any(item.type == 'eventually' for item in self.assertions) and self.automation not in ('http', 'manual'):
            raise ValueError('轮询断言（eventually）仅支持 HTTP 执行方式。')
        if any(item.type == 'sql' for item in self.assertions) and self.automation not in ('http', 'manual'):
            raise ValueError('数据库断言（sql）仅支持 HTTP 执行方式。')
        return self


class CalibrationSnapshot(Input):
    """批量校准前后快照：只覆盖断言与标签，其余字段恢复时以库里现值为准。"""
    assertions: List[AssertionInput] = Field(default_factory=list)
    tags: List[str] = Field(default_factory=list)


class CalibrationBatchItem(Input):
    caseId: Identifier
    title: Text
    runId: OptionalIdentifier = None
    before: CalibrationSnapshot
    after: CalibrationSnapshot


class CalibrationBatchInput(Input):
    items: List[CalibrationBatchItem] = Field(min_length=1)
    actor: Optional[Text] = None


class ScenarioStepInput(Input):
    caseId: Identifier
    variables: Dict[str, str] = Field(default_factory=dict)
    extract: List[ExtractInput] = Field(default_factory=list)


class ScenarioInput(Entity):
    name: Text
    description: str = ''
    systemId: OptionalIdentifier = None
    priority: Priority = 'P1'
    steps: List[ScenarioStepInput] = Field(default_factory=list, max_length=200)


class ChangeInput(Entity):
    title: Text
    description: str = ''
    diff: str = ''
    modules: List[Identifier] = Field(default_factory=list)
    prUrl: Optional[str] = None
    # 分支范围来源：保存后可在编辑页回读，分析仍以实际读取到的 diff 为准。
    repoPath: str = Field(default='', max_length=1000)
    baseRef: str = Field(default='', max_length=200)
    headRef: str = Field(default='', max_length=200)


class GitDiffInput(Input):
    repoPath: str = Field(min_length=1, max_length=1000)
    baseRef: str = Field(min_length=1, max_length=200)
    # 留空表示对比起始点与当前工作区（不含未跟踪文件）。
    headRef: str = Field(default='', max_length=200)
    maxBytes: int = Field(default=1_000_000, ge=10_000, le=5_000_000, strict=True)


class AISettingsInput(Input):
    enabled: bool = False
    baseUrl: str = ''
    model: str = ''
    apiKey: Optional[str] = None
    hasKey: Optional[bool] = Field(default=None, exclude=True)

    @field_validator('baseUrl')
    @classmethod
    def valid_url(cls, value):
        if value:
            parsed = urlsplit(value)
            if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username
                    or parsed.password or parsed.query or parsed.fragment):
                raise ValueError('AI baseUrl must be an HTTP(S) URL without credentials, query or fragment')
        return value.rstrip('/')


class SettingsInput(Input):
    ai: AISettingsInput


class AnalyzeInput(Input):
    changeId: Identifier


class PruneInput(Input):
    olderThanDays: int = Field(ge=1, le=3650, strict=True)


class RunInput(Input):
    name: Text
    changeId: OptionalIdentifier = None
    suiteId: OptionalIdentifier = None
    # 主动复跑探测（G4-1）来源标记：由 /api/flakyProbes/{id}/run 写入，普通执行不带。
    probeId: OptionalIdentifier = None
    environmentId: Identifier
    # 跨系统 E2E 的逻辑批次号；执行时注入 X-Trade-Batch，并提供 {{run.batchNo}} 变量。
    batchNo: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]] = None
    caseIds: List[Identifier] = Field(default_factory=list, max_length=1000)
    scenarioIds: List[Identifier] = Field(default_factory=list, max_length=200)
    parallel: int = Field(default=1, ge=1, le=8, strict=True)
    retries: int = Field(default=0, ge=0, le=2, strict=True)
    failFast: bool = False


class SuiteScheduleInput(Input):
    enabled: bool = False
    intervalMinutes: int = Field(default=60, ge=5, le=1440, strict=True)


class SuiteSelectionInput(Input):
    """动态筛选集规则：按标签 / 责任人 / 优先级 / 能力模块圈定用例，执行时实时解析。

    各维度之间取交集；tags 任一命中即可（OR），owner 精确匹配。系统范围沿用套件
    systemId。开启后至少需要一个条件；关闭或空条件视为未配置（兼容旧记录）。
    """
    enabled: bool = False
    tags: List[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]] = Field(default_factory=list, max_length=20)
    owner: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ''
    priorities: List[Priority] = Field(default_factory=list, max_length=3)
    moduleIds: List[Identifier] = Field(default_factory=list, max_length=100)

    @model_validator(mode='after')
    def has_criteria(self):
        if self.enabled and not (self.tags or self.owner.strip() or self.priorities or self.moduleIds):
            raise ValueError('动态筛选已开启但未设置任何条件：请至少填写标签、责任人、优先级或能力模块之一。')
        return self


class SuiteInput(Entity):
    name: Text
    systemId: OptionalIdentifier = None
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ''
    purpose: Literal['smoke', 'regression', 'patrol'] = 'smoke'
    caseIds: List[Identifier] = Field(default_factory=list, max_length=1000)
    scenarioIds: List[Identifier] = Field(default_factory=list, max_length=200)
    environmentId: OptionalIdentifier = None
    parallel: int = Field(default=2, ge=1, le=8, strict=True)
    retries: int = Field(default=0, ge=0, le=2, strict=True)
    failFast: bool = False
    schedule: SuiteScheduleInput = Field(default_factory=SuiteScheduleInput)
    selection: SuiteSelectionInput = Field(default_factory=SuiteSelectionInput)

    @model_validator(mode='after')
    def has_cases(self):
        from backend.suites import selection_active
        if not self.caseIds and not self.scenarioIds and not selection_active(self.selection.model_dump()):
            raise ValueError('套件至少需要选择一条用例、一个回归场景，或开启带条件的动态筛选。')
        return self


class SuiteRunInput(Input):
    environmentId: OptionalIdentifier = None
    parallel: Optional[int] = Field(default=None, ge=1, le=8, strict=True)
    retries: Optional[int] = Field(default=None, ge=0, le=2, strict=True)
    failFast: Optional[bool] = None
    batchNo: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]] = None
    name: Optional[Text] = None


class QuarantineInput(Input):
    """flaky 隔离开关：quarantined=True 隔离（可附原因），False 解除并清掉痕迹。"""
    quarantined: bool
    note: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]] = None


class RetryRunInput(Input):
    """按失败归因事件批量重跑：resultIds 指定只重跑哪些失败结果；缺省重跑全部失败项。"""
    resultIds: Optional[List[Identifier]] = Field(default=None, max_length=1000)


class TrafficDraftInput(Input):
    systemId: Identifier
    moduleId: OptionalIdentifier = None
    text: Optional[Annotated[str, StringConstraints(max_length=2_000_000)]] = None
    records: Optional[Any] = None

    @model_validator(mode='after')
    def has_source(self):
        if (self.text is None or not self.text.strip()) and self.records is None:
            raise ValueError('请提供录制内容：text（JSON 文本）或 records（请求/响应数组）。')
        return self


class CaseDraftFromFailureInput(Input):
    """从一次失败执行的结果生成骨架用例草稿（请求复用源用例，断言取自失败样本响应）。"""
    runId: Identifier
    resultId: Identifier
    stepId: OptionalIdentifier = None
    title: Optional[Text] = None


class CiGateInput(Input):
    """PR 合并门禁：按 git 变更范围找受影响用例，实时跑一轮并给出是否放行。

    变更来源二选一：
    - changedFiles：调用方（CLI / CI runner）已在本地算好的变更文件列表（推荐，服务端无需 git 与仓库访问）；
    - repoPath + baseRef（+ headRef）：由服务端执行只读 git diff（需服务端环境可访问仓库且装有 git）。

    scope='release'（G6-4 发布前全量卡点）：不看变更范围，跑全部在用系统的可执行用例
    （systemId 可收敛到单系统）；此时变更来源字段全部忽略，可不提供。
    """
    scope: Literal['change', 'release'] = 'change'
    systemId: OptionalIdentifier = None
    changedFiles: Optional[List[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]]] = Field(default=None, max_length=5000)
    repoPath: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ''
    baseRef: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ''
    headRef: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = 'HEAD'
    environmentId: OptionalIdentifier = None
    parallel: int = Field(default=2, ge=1, le=8, strict=True)
    retries: int = Field(default=0, ge=0, le=2, strict=True)
    failFast: bool = False
    dryRun: bool = False
    waitSeconds: int = Field(default=120, ge=0, le=600, strict=True)
    name: Optional[Text] = None
    batchNo: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]] = None

    @model_validator(mode='after')
    def has_change_source(self):
        if self.scope == 'release':
            return self
        if self.changedFiles is None and not (self.repoPath and self.baseRef):
            raise ValueError('请提供 changedFiles（变更文件列表），或同时提供 repoPath 与 baseRef 由服务端读取 git diff。')
        return self


class FlakyProbeInput(Entity):
    """主动复跑探测（G4-1）：对指定用例重复执行 N 轮统计失败率，不依赖历史翻转。

    每轮一个独立执行任务（retries 固定 0，重试通过会掩盖偶发失败）；数据驱动
    用例按组展开，每轮每组各计一次样本。verdict 口径见 backend/flaky_probe.py。
    """
    name: Text
    caseId: Identifier
    environmentId: Identifier
    rounds: int = Field(default=5, ge=2, le=20, strict=True)


class DefectChannelInput(Input):
    """缺陷单推送通道（Jira / 禅道 / 通用 Webhook）；token 为 None 表示沿用已存令牌。"""
    provider: Literal['jira', 'zentao', 'webhook'] = 'webhook'
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ''
    webhookUrl: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ''
    projectKey: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ''
    issueType: Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)] = ''
    token: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]] = None
    enabled: bool = True


class ReportSubscriptionInput(Input):
    """套件报告推送订阅：webhook 或 email；token 为 None 表示沿用已存令牌。"""
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ''
    suiteId: OptionalIdentifier = None
    kind: Literal['webhook', 'email'] = 'webhook'
    target: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ''
    token: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]] = None
    onResult: Literal['always', 'failed', 'success'] = 'always'
    enabled: bool = True

    @model_validator(mode='after')
    def valid_target(self):
        from backend.notifications import validate_target
        if self.target:
            validate_target(self.kind, self.target)
        return self


class SmtpSettingsInput(Input):
    """邮件推送的 SMTP 配置；password 为 None 表示沿用已存密码。"""
    host: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ''
    port: int = Field(default=465, ge=1, le=65535, strict=True)
    user: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ''
    password: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]] = None
    fromAddr: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ''
    useTls: bool = True
    enabled: bool = False


class DefectCreateInput(Input):
    """失败一键建缺陷单：复用失败分流定位到的叶子结果，默认标题/描述/复现命令由后端补齐。"""
    runId: Identifier
    resultId: Identifier
    stepId: OptionalIdentifier = None
    title: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]] = None
    description: Annotated[str, StringConstraints(max_length=10000)] = ''
    severity: Literal['high', 'medium', 'low'] = 'medium'
    assignee: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ''
    repro: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ''


class CaseImportInput(Input):
    text: str = Field(min_length=1, max_length=2_000_000)
    systemId: Identifier


class PostmanImportInput(Input):
    collection: Dict[str, Any]
    environment: Optional[Dict[str, Any]] = None
    systemId: Identifier
    moduleId: OptionalIdentifier = None


class OpenApiImportInput(Input):
    text: Optional[Annotated[str, StringConstraints(max_length=10_000_000)]] = None
    url: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]] = None
    systemId: OptionalIdentifier = None
    keys: Optional[List[Annotated[str, StringConstraints(max_length=500)]]] = Field(default=None, max_length=500)
    errorMode: Literal['auto', 'spec', 'envelope'] = 'auto'
    errorCode: int = Field(default=40000, ge=1, le=99999)
    pathErrorCode: int = Field(default=50000, ge=1, le=99999)
    authErrorCode: int = Field(default=40100, ge=1, le=99999)
    successCode: int = Field(default=0, ge=0, le=99999)

    @model_validator(mode='after')
    def exactly_one_source(self):
        if bool(self.text and self.text.strip()) == bool(self.url and self.url.strip()):
            raise ValueError('请提供文档内容（text）或文档 URL 之一，且只能提供一个。')
        return self


class Recommendation(Input):
    caseId: Identifier
    score: float = Field(ge=0, le=100)
    reason: Text


class FileMatch(Input):
    path: Annotated[str, StringConstraints(max_length=500)]
    moduleIds: List[Identifier] = Field(default_factory=list, max_length=1000)


class AnalysisResult(Input):
    provider: Literal['rules', 'llm'] = 'llm'
    recommendations: List[Recommendation] = Field(max_length=1000)
    scenarioIds: List[Identifier] = Field(max_length=200)
    impactedModuleIds: List[Identifier] = Field(max_length=1000)
    risks: List[str] = Field(max_length=100)
    summary: Annotated[str, StringConstraints(min_length=1, max_length=5000)]
    fileMatches: List[FileMatch] = Field(default_factory=list, max_length=500)


class QuickRequestInput(RequestInput):
    environmentId: Identifier
    body: Annotated[str, StringConstraints(max_length=200_000)] = ''

    @field_validator('url')
    @classmethod
    def required_url(cls, value):
        if not value.strip():
            raise ValueError('url is required')
        return value.strip()


class EnvironmentBulkUpdateInput(Input):
    match: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    replace: Annotated[str, StringConstraints(max_length=500)] = ''
    environmentIds: List[Identifier] = Field(default_factory=list, max_length=500)
    apply: bool = False
    actor: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]] = None


class CleanupInput(Input):
    prefix: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)] = 'radar-verify-'
    apply: bool = False

    @field_validator('prefix')
    @classmethod
    def safe_prefix(cls, value):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', value):
            raise ValueError('prefix only allows letters, numbers, dot, underscore and dash')
        return value


ENTITY_SCHEMAS = {'systems': SystemInput, 'domains': DomainInput, 'modules': ModuleInput, 'environments': EnvironmentInput,
                  'cases': CaseInput, 'scenarios': ScenarioInput, 'changes': ChangeInput, 'suites': SuiteInput,
                  'flakyProbes': FlakyProbeInput}

AssertionInput.model_rebuild()
