"""转场调度领域服务：转场计划必须引用已确认的蜂场和蜂群。

排定转场（发车）时依次校验：
1. 关联蜂场、蜂群均已确认；
2. 转运日期必须落入目标蜜源一张「已确认」花期记录（核准花窗）的窗口内
   （开花始日 ≤ 转运日 ≤ 盛花日期），花窗信息会快照到计划上，已发车批次可回溯；
3. 同一车辆同一班次（运输车辆 + 转运日期）在到期前只核准一张计划。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


def parse_day(value: Any) -> date | None:
    """把 YYYY-MM-DD 文本解析成日期；无法解析时返回 None。"""
    if not value:
        return None
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


class MigrationService(BaseModuleService):
    MODULE = "migration"
    ENTITY = "转场计划"
    OPERATION_TERM = "排定转场"
    LIST_FIELDS = ["出发蜂场", "目标蜜源", "转运日期", "运输车辆", "核准花窗", "关联蜂场", "关联蜂群", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["出发蜂场", "目标蜜源", "转运日期", "关联蜂场", "关联蜂群"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"排定转场": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def validate_create(self, values: dict[str, Any]) -> tuple[bool, str]:
        apiary_id = values.get("关联蜂场")
        colony_id = values.get("关联蜂群")

        if apiary_id is not None:
            try:
                aid = int(apiary_id)
            except (ValueError, TypeError):
                return False, f"关联蜂场 ID 无效：{apiary_id}"
            if not store.exists("apiary_site", aid):
                return False, f"关联蜂场 {aid} 不存在或已被撤回"

        if colony_id is not None:
            try:
                cid = int(colony_id)
            except (ValueError, TypeError):
                return False, f"关联蜂群 ID 无效：{colony_id}"
            if not store.exists("colony", cid):
                return False, f"关联蜂群 {cid} 不存在或已被撤回"

            # 蜂群的关联蜂场必须与转场计划的关联蜂场一致
            colony_entry = store.find("colony", cid)
            if colony_entry and apiary_id is not None:
                colony_apiary = str(colony_entry.get("关联蜂场", ""))
                if colony_apiary != str(apiary_id):
                    return False, f"蜂群 {cid} 不属于蜂场 {apiary_id}（蜂群关联蜂场为 {colony_apiary}）"

        return True, ""

    def find_approved_window(self, target: str, transport_day: date) -> dict[str, Any] | None:
        """查找覆盖转运日的已核准花窗：同蜜源、已确认、开花始日 ≤ 转运日 ≤ 盛花日期。"""
        for record in store.find_by_field("floral_period", "蜜源植物", target):
            if record.get("status") != "已确认":
                continue
            start = parse_day(record.get("开花始日"))
            end = parse_day(record.get("盛花日期"))
            if start is None or end is None:
                continue
            if start <= transport_day <= end:
                return record
        return None

    def find_conflicting_shift(self, vehicle: str, transport_day: str, exclude_id: int | None = None) -> dict[str, Any] | None:
        """查找同一车辆同一班次（车辆 + 转运日期）已核准的其他计划。"""
        if not vehicle:
            return None
        for row in store.rows(self.MODULE):
            if exclude_id is not None and int(row.get("id", 0)) == exclude_id:
                continue
            if row.get("status") != "已确认":
                continue
            if str(row.get("运输车辆", "")) == str(vehicle) and str(row.get("转运日期", "")) == str(transport_day):
                return row
        return None

    def validate_action(self, entry: dict[str, Any], action: str) -> tuple[bool, str]:
        if action == "排定转场":
            apiary_id = entry.get("关联蜂场")
            colony_id = entry.get("关联蜂群")

            if apiary_id is not None:
                try:
                    aid = int(apiary_id)
                except (ValueError, TypeError):
                    return False, f"关联蜂场 ID 无效：{apiary_id}"
                if not store.exists_confirmed("apiary_site", aid):
                    return False, f"关联蜂场 {aid} 未确认，请先确认蜂场"

            if colony_id is not None:
                try:
                    cid = int(colony_id)
                except (ValueError, TypeError):
                    return False, f"关联蜂群 ID 无效：{colony_id}"
                if not store.exists_confirmed("colony", cid):
                    return False, f"关联蜂群 {cid} 未确认，请先确认蜂群"

            # 蜂群转运日必须落在目的地已核准的花窗里才可发车
            target = entry.get("目标蜜源", "")
            transport_day = parse_day(entry.get("转运日期"))
            if transport_day is None:
                return False, f"转运日期「{entry.get('转运日期')}」格式无效，应为 YYYY-MM-DD"

            floral_records = store.find_by_field("floral_period", "蜜源植物", target) if target else []
            active_floral = [r for r in floral_records if r.get("status") == "已确认"]
            if not active_floral:
                return False, f"目标蜜源「{target}」暂无已确认的花期记录，建议先建立花期监测数据"

            window = self.find_approved_window(target, transport_day)
            if window is None:
                return False, (
                    f"目标蜜源「{target}」在 {transport_day.isoformat()} 当日没有已核准的开放花窗，"
                    "暂不可发车，可登记无花窗转场待办并领取可复排回执"
                )

            # 同一车辆同一班次到期前只给一张计划
            vehicle = entry.get("运输车辆", "")
            conflict = self.find_conflicting_shift(vehicle, entry.get("转运日期", ""), exclude_id=int(entry.get("id", 0)))
            if conflict is not None:
                return False, (
                    f"车辆「{vehicle}」在 {entry.get('转运日期')} 班次已核准计划"
                    f" {conflict.get('登记编号')}（记录 {conflict.get('id')}），同一班次到期前只给一张计划"
                )

        return True, ""

    def run_action(self, entry_id: int, action: str, values: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
        # 排定转场成功时把当时核准的花窗快照到计划上，已发车批次仍可查当时用过的花窗
        entry = store.find(self.MODULE, entry_id)
        snapshot_window = None
        if entry is not None and action == "排定转场":
            transport_day = parse_day(entry.get("转运日期"))
            if transport_day is not None:
                snapshot_window = self.find_approved_window(entry.get("目标蜜源", ""), transport_day)

        result, message = super().run_action(entry_id, action)
        if result is not None and action == "排定转场" and snapshot_window is not None:
            result["核准花窗"] = (
                f"{snapshot_window.get('登记编号', '')} "
                f"{snapshot_window.get('开花始日', '')}~{snapshot_window.get('盛花日期', '')}"
            ).strip()
        return result, message
