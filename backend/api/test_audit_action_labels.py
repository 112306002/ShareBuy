"""
操作紀錄的類型都要有中文名稱，平台端才不會看到 update_vendor_shipping_fee_payer 這種程式代碼。

1. 掃過程式碼裡所有寫入操作紀錄的地方（AdminAuditLogs.objects.create、platform_returns 和
   unclaimed_packages 的 _audit），每個 action_type 都要在 AUDIT_ACTION_LABELS 裡
2. 前端 admin/auditActionLabels.js 的 AUDIT_ACTION_LABELS 要跟後端一模一樣（篩選選單用）
3. 找不到中文名稱時顯示「其他操作」，不顯示代碼
"""
import ast
import re
from pathlib import Path

from django.test import SimpleTestCase

from api.views.platform.admins import (
    AUDIT_ACTION_LABELS, LEGACY_AUDIT_ACTION_LABELS, UNKNOWN_AUDIT_ACTION_LABEL, audit_action_label,
)

BACKEND_DIR = Path(__file__).resolve().parent.parent
FRONTEND_LABELS_FILE = BACKEND_DIR.parent / 'frontend' / 'src' / 'admin' / 'auditActionLabels.js'
# 這兩個檔案用自己的 _audit(admin, action_type, ...) 包一層寫入
AUDIT_HELPER_NAMES = {'_audit'}


def _action_values(expr, function_node):
    """action_type 這個運算式可能的值。'a' if x == 'approve' else 'b' 只取 a、b，不取條件裡的字串；
    變數就往同一個函式找它被設成哪些值（例如 audit_action_type = 'approve_vendor'）。"""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return {expr.value}
    if isinstance(expr, ast.IfExp):
        return _action_values(expr.body, function_node) | _action_values(expr.orelse, function_node)
    if isinstance(expr, ast.Name):
        found = set()
        for node in ast.walk(function_node):
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == expr.id for t in node.targets):
                found |= _action_values(node.value, function_node)
        return found
    return set()


def _is_audit_create(call):
    func = call.func
    return (
        isinstance(func, ast.Attribute) and func.attr == 'create'
        and isinstance(func.value, ast.Attribute) and func.value.attr == 'objects'
        and isinstance(func.value.value, ast.Name) and func.value.value.id == 'AdminAuditLogs'
    )


def _written_action_types():
    """回傳 {action_type: 出現的位置}；變數的話往同一個函式找它被設成哪些字串。"""
    written = {}
    for path in [*(BACKEND_DIR / 'api').rglob('*.py'), *(BACKEND_DIR / 'payments').rglob('*.py')]:
        if path.name.startswith('test') or 'migrations' in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for function in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            if function.name in AUDIT_HELPER_NAMES:
                continue  # 包裝函式自己的 create 用的是參數，呼叫端會被掃到
            for call in [n for n in ast.walk(function) if isinstance(n, ast.Call)]:
                if _is_audit_create(call):
                    expr = next((k.value for k in call.keywords if k.arg == 'action_type'), None)
                elif isinstance(call.func, ast.Name) and call.func.id in AUDIT_HELPER_NAMES and len(call.args) >= 2:
                    expr = call.args[1]
                else:
                    continue
                if expr is None:
                    continue
                for value in _action_values(expr, function):
                    written.setdefault(value, f'{path.relative_to(BACKEND_DIR)}:{call.lineno}')
    return written


def _frontend_labels():
    source = FRONTEND_LABELS_FILE.read_text(encoding='utf-8')
    block = re.search(r'export const AUDIT_ACTION_LABELS = \{(.*?)\n\};', source, re.S).group(1)
    return re.findall(r"^\s*([a-z_]+):\s*'([^']*)',", block, re.M)


class AuditActionLabelTests(SimpleTestCase):

    def test_scanner_finds_known_writes(self):
        # 確認掃描本身有效：各種寫法（直接寫、條件式、變數、_audit 包裝）都要掃得到
        written = _written_action_types()
        for action in ('create_admin', 'approve_coupon_disable', 'reject_coupon_disable',
                       'approve_vendor', 'review_vendor', 'return_reject', 'unclaimed_record_add',
                       'update_vendor_shipping_fee_payer'):
            self.assertIn(action, written)

    def test_every_written_action_type_has_label(self):
        missing = {action: where for action, where in _written_action_types().items()
                   if action not in AUDIT_ACTION_LABELS}
        self.assertEqual(
            missing, {},
            '\n這些操作類型沒有中文名稱，平台端會顯示成「其他操作」。請加進 api/views/platform/admins.py 的 '
            'AUDIT_ACTION_LABELS，以及前端 frontend/src/admin/auditActionLabels.js',
        )

    def test_legacy_action_types_are_no_longer_written(self):
        still_written = sorted(set(_written_action_types()) & set(LEGACY_AUDIT_ACTION_LABELS))
        self.assertEqual(still_written, [], '\n這些類型還在寫入，請從 LEGACY_AUDIT_ACTION_LABELS 移到 AUDIT_ACTION_LABELS')

    def test_frontend_labels_match_backend(self):
        self.assertEqual(
            _frontend_labels(), list(AUDIT_ACTION_LABELS.items()),
            '\n前端 frontend/src/admin/auditActionLabels.js 的 AUDIT_ACTION_LABELS 要跟後端一樣（名稱和順序）',
        )

    def test_unknown_action_type_never_shows_code(self):
        self.assertEqual(audit_action_label('some_new_action'), UNKNOWN_AUDIT_ACTION_LABEL)
        self.assertEqual(audit_action_label('update_vendor_shipping_fee_payer'), '變更廠商運費負擔方')
