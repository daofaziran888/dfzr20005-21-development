"""无花窗转场待办（可复排回执）领域服务。

排车员排定转场时若目的地当日没有已核准花窗，工作台可凭原转场计划登记复查，
生成一张「待复查」的可复排回执：回执保留原计划号与退回原因。
花期审核结束后，对回执执行「重试排车」：
- 花窗仍未齐或车辆班次冲突时退回并说明原因，回执保持待复查；
- 校验通过则用原计划内容登记一张新班次转场计划并完成排定，
  花窗快照落在新计划上，回执转为「已复排」并回填新计划号。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.migration import MigrationService
from app.store import store


class MigrationReceiptService(BaseModuleService):
    MODULE = "migration_receipt"
    ENTITY = "可复排回执"
    OPERATION_TERM = "登记复查"
    LIST_FIELDS = [
        "原计划号", "原计划ID", "出发蜂场", "目标蜜源", "转运日期", "运输车辆",
        "退回原因", "新计划号", "关联蜂场", "关联蜂群",
        "回执编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["原计划ID"]
    STATUS_ORDER = ["待复查", "已复排"]
    ACTION_RULES = {"重试排车": "已复排"}
    NEGATIVE_ACTIONS: list[str] = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing

        # 用原计划登记复查：原计划必须存在且未撤回
        try:
            original_id = int(values["原计划ID"])
        except (ValueError, TypeError):
            return None, [f"原计划 ID 无效：{values.get('原计划ID')}"]
        original = store.find("migration", original_id)
        if original is None or original.get("status") == "已撤回":
            return None, [f"原转场计划 {original_id} 不存在或已撤回，无法登记复查"]

        # 未显式填写的内容全部从原计划带出，保证待复查里能核对原计划号
        filled = dict(values)
        copied_fields = [
            "出发蜂场", "目标蜜源", "转运日期", "运输车辆",
            "关联蜂场", "关联蜂群", "负责人",
        ]
        for field in copied_fields:
            if not str(filled.get(field) or "").strip():
                filled[field] = original.get(field)
        if not str(filled.get("原计划号") or "").strip():
            filled["原计划号"] = original.get("登记编号", "")
        if not str(filled.get("退回原因") or "").strip():
            filled["退回原因"] = "目的地当日无已核准开放花窗，排车失败退回"

        rows = store.rows(self.MODULE)
        receipt_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        entry: dict[str, Any] = {"id": receipt_id}
        entry.update({field: filled.get(field) for field in self.LIST_FIELDS})
        if not str(entry.get("回执编号") or "").strip():
            entry["回执编号"] = f"RCPT-2026-{receipt_id:03d}"
        entry["新计划号"] = entry.get("新计划号") or ""
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    def run_action(self, entry_id: int, action: str, values: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
        if action != "重试排车":
            return super().run_action(entry_id, action, values)

        receipt = store.find(self.MODULE, entry_id)
        if receipt is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if receipt.get("status") == "已复排":
            return None, f"回执 {receipt.get('回执编号', entry_id)} 已复排，不能重复排车"

        # 复排时可带上新班次参数（转运日期、运输车辆）覆盖原计划值；
        # 不带则沿用原计划，落在原计划登记的复查数据上重试。
        override_fields = ["转运日期", "运输车辆", "目标蜜源", "出发蜂场"]
        for field in override_fields:
            if values and str(values.get(field) or "").strip():
                receipt[field] = values[field]

        migration_svc = MigrationService()

        new_reg_no = f"{receipt.get('原计划号', '')}-R{entry_id}"
        # 先用候选数据走一遍排定转场校验（蜂场蜂群、花窗、班次冲突），
        # 不通过则不落任何新计划，回执保持待复查，可再次重试。
        candidate = {
            "id": 0,
            "出发蜂场": receipt.get("出发蜂场"),
            "目标蜜源": receipt.get("目标蜜源"),
            "转运日期": receipt.get("转运日期"),
            "运输车辆": receipt.get("运输车辆"),
            "关联蜂场": receipt.get("关联蜂场"),
            "关联蜂群": receipt.get("关联蜂群"),
            "登记编号": new_reg_no,
        }
        ok, msg = migration_svc.validate_action(candidate, "排定转场")
        if not ok:
            # 花期未齐或班次冲突：说明原因，回执保持待复查
            return None, msg

        # 用原计划内容登记新班次计划（草稿），再走统一的排定转场完成发车
        new_values = {
            "出发蜂场": receipt.get("出发蜂场"),
            "目标蜜源": receipt.get("目标蜜源"),
            "转运日期": receipt.get("转运日期"),
            "运输车辆": receipt.get("运输车辆"),
            "关联蜂场": receipt.get("关联蜂场"),
            "关联蜂群": receipt.get("关联蜂群"),
            "登记编号": new_reg_no,
            "负责人": receipt.get("负责人"),
            "备注说明": f"由可复排回执 {receipt.get('回执编号', entry_id)} 复排，原计划 {receipt.get('原计划号', '')}",
        }
        new_entry, errors = migration_svc.create_entry(new_values)
        if new_entry is None:
            return None, f"复排登记失败：{'、'.join(errors)}"

        planned, message = migration_svc.run_action(int(new_entry["id"]), "排定转场")
        if planned is None:
            return None, message

        # 排车成功：回执转已复排并回填新计划号，调度可确认真正获准的计划
        receipt["status"] = "已复排"
        receipt["pending"] = False
        receipt["abnormal"] = False
        receipt["新计划号"] = planned.get("登记编号", "")
        receipt["备注说明"] = (
            f"{receipt.get('备注说明') or ''} 已复排为新计划 {receipt['新计划号']}"
        ).strip()
        return receipt, f"回执已复排，新转场计划 {receipt['新计划号']} 排定成功"
