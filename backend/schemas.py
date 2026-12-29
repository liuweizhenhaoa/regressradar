"""Validated API input contracts. Secrets are serialized only by private storage code."""
import re
from typing import Annotated, Any, Dict, List, Literal, Optional
from urllib.parse import urlsplit

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, field_validator, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
OptionalIdentifier = Annotated[Optional[Identifier], BeforeValidator(lambda value: None if isinstance(value, str) and not value.strip() else value)]
Priority = Literal['P0', 'P1', 'P2']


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


class AssertionInput(Input):
    type: Literal['status', 'json', 'contains', 'duration']
    path: Optional[str] = None
    expected: Any = None
    op: Literal['eq', 'ne'] = 'eq'
    # 断言来源标记（如 run:<runId>）：按最近执行响应生成的建议断言保留出处，
    # 供人工确认契约时追溯；不影响断言执行语义。
    source: Optional[Text] = None

    @model_validator(mode='after')
    def op_only_for_json(self):
        if self.op != 'eq' and self.type != 'json':
            raise ValueError('只有 JSON 断言支持 ne（不等于）比较。')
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


class CaseInput(Entity):
    title: Text
    systemId: Identifier
    moduleId: OptionalIdentifier = None
    type: Literal['API', 'UI', 'UNIT', 'E2E', 'MANUAL'] = 'API'
    priority: Priority = 'P1'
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

    @model_validator(mode='after')
    def supported_executor(self):
        if self.type in ('UNIT', 'MANUAL') and self.automation != 'manual':
            raise ValueError('UNIT / MANUAL 尚不支持自动执行，请选择手动验证。')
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
    environmentId: Identifier
    # 跨系统 E2E 的逻辑批次号；执行时注入 X-Trade-Batch，并提供 {{run.batchNo}} 变量。
    batchNo: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]] = None
    caseIds: List[Identifier] = Field(default_factory=list, max_length=1000)
    scenarioIds: List[Identifier] = Field(default_factory=list, max_length=200)
    parallel: int = Field(default=1, ge=1, le=8, strict=True)
    retries: int = Field(default=0, ge=0, le=2, strict=True)
    failFast: bool = False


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
                  'cases': CaseInput, 'scenarios': ScenarioInput, 'changes': ChangeInput}
