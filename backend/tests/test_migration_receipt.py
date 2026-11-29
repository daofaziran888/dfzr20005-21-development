"""无花窗转场待办与可复排回执的端到端业务测试。

完整故事：
1. 排车员接到九月待出发计划，目的地当日无已核准花窗，排车失败；
2. 工作台凭原计划登记无花窗转场待办，领到一张待复查、可复排的回执；
3. 花期监测补录并核准新花窗后，用原计划（回执）重试排车；
4. 同班已有装车记录的乙场计划再申请同一辆车，被「一班次一计划」规则拒绝；
5. 调度确认最后一个班次给了哪张单，并能查到前一日已发出车号与其快照花窗；
6. 另一张回执仍留在待复查，可从待办接续办理。
"""
from __future__ import annotations

from app.services import service_for
from app.store import store


def _new_apiary_and_colony(apiary_name: str, colony_no: int) -> tuple[int, int]:
    """登记一对已确认的蜂场/蜂群，避免与种子数据主键冲突。"""
    site_rows = store.rows("apiary_site")
    apiary_id = max((int(row["id"]) for row in site_rows), default=0) + 1
    site_rows.append({
        "id": apiary_id, "status": "已确认", "pending": False, "abnormal": False,
        "地理位置": apiary_name, "蜜源植被": "测试蜜源", "通风朝向": "南坡",
        "水源距离": "200m", "登记编号": f"APIA-T-{apiary_id}", "负责人": "测试员",
        "生效版本": "V1.0", "备注说明": "无花窗转场测试蜂场",
    })
    colony_rows = store.rows("colony")
    colony_id = max((int(row["id"]) for row in colony_rows), default=0) + 1
    colony_rows.append({
        "id": colony_id, "status": "已确认", "pending": False, "abnormal": False,
        "蜂种品系": "测试蜂种", "群势框数": f"{colony_no}框", "蜂王年龄": "1龄",
        "产卵能力": "日产卵1500粒", "关联蜂场": apiary_id,
        "登记编号": f"COLO-T-{colony_id}", "负责人": "测试员",
        "生效版本": "V1.0", "备注说明": "无花窗转场测试蜂群",
    })
    return apiary_id, colony_id


def _new_floral(plant: str, apiary_id: int, start: str, end: str, status: str = "草稿") -> int:
    rows = store.rows("floral_period")
    floral_id = max((int(row["id"]) for row in rows), default=0) + 1
    rows.append({
        "id": floral_id, "status": status,
        "pending": status != "已确认", "abnormal": False,
        "蜜源植物": plant, "开花始日": start, "盛花日期": end,
        "流蜜强度": "测试", "关联蜂场": apiary_id,
        "登记编号": f"FLOR-T-{floral_id}", "负责人": "测试员",
        "生效版本": "V1.0", "备注说明": "无花窗转场测试花窗",
    })
    return floral_id


def _new_migration(values: dict) -> dict:
    entry, missing = service_for("migration").create_entry(values)
    assert entry is not None, f"测试前置登记失败：{missing}"
    return entry


class TestNoWindowTransitionFlow:
    """九月计划无花窗 → 回执 → 花窗审核 → 复排 → 班次冲突 → 待办接续。"""

    def test_full_receipt_and_reschedule_story(self):
        migration_svc = service_for("migration")
        receipt_svc = service_for("migration_receipt")
        floral_svc = service_for("floral_period")

        # 甲场、乙场各一对已确认蜂场蜂群，各自使用不同蜜源，避免互相干扰。
        jia_apiary, jia_colony = _new_apiary_and_colony("甲场-九月转场测试", 10)
        yi_apiary, yi_colony = _new_apiary_and_colony("乙场-同班装车测试", 11)
        jia_plant = f"甲场九月蜜源-{jia_apiary}"
        yi_plant = f"乙场九月蜜源-{yi_apiary}"

        vehicle = f"测试蜂车-晋A·T{jia_apiary:02d}"

        # 1) 给甲场一张约在 9 月 10 日、但当日花窗没确认的转运单。
        plan_a = _new_migration({
            "出发蜂场": "甲场（待转）", "目标蜜源": jia_plant,
            "转运日期": "2026-09-10", "运输车辆": vehicle,
            "关联蜂场": jia_apiary, "关联蜂群": jia_colony,
            "登记编号": f"MIGR-T-A-{jia_apiary}", "负责人": "刘队长",
        })
        # 排车失败：目的地当日没有已确认花窗，只给退回原因。
        failed, message = migration_svc.run_action(int(plan_a["id"]), "排定转场")
        assert failed is None
        assert "花窗" in message or "花期记录" in message
        assert plan_a["status"] == "草稿"

        # 2) 工作台提供办理入口：用原计划登记复查，拿到一张可复排回执。
        receipt, missing = receipt_svc.create_entry({"原计划ID": plan_a["id"]})
        assert receipt is not None, f"回执登记失败：{missing}"
        assert receipt["status"] == "待复查"
        assert receipt["pending"] is True
        # 待复查里能核对原计划号与退回原因。
        assert receipt["原计划号"] == plan_a["登记编号"]
        assert receipt["原计划ID"] == plan_a["id"]
        assert "花窗" in receipt["退回原因"]
        assert receipt["转运日期"] == "2026-09-10"

        # 3) 花期监测补录甲场新花窗（9/11~9/20），审核结束前重试仍应失败。
        floral_id = _new_floral(jia_plant, jia_apiary, "2026-09-11", "2026-09-20", status="草稿")
        again, reason = receipt_svc.run_action(int(receipt["id"]), "重试排车")
        assert again is None
        assert "花窗" in reason or "花期记录" in reason
        # 花期未齐时回执保持待复查，不会丢失待办。
        assert store.find("migration_receipt", int(receipt["id"]))["status"] == "待复查"

        # 审核结束：确认 9 月 11 日的新花窗。
        floral_svc.run_action(floral_id, "记录花期")
        assert store.find("floral_period", floral_id)["status"] == "已确认"

        # 4) 用原计划继续办理：复排到 9/11（落在已核准花窗内）。
        done, ok_msg = receipt_svc.run_action(
            int(receipt["id"]), "重试排车",
            {"转运日期": "2026-09-11", "运输车辆": vehicle},
        )
        assert done is not None, ok_msg
        assert done["status"] == "已复排"
        assert done["pending"] is False
        assert done["新计划号"]

        # 新班次计划真正获准，并快照了当时用过的花窗。
        new_plans = [
            row for row in store.rows("migration")
            if row.get("登记编号") == done["新计划号"]
        ]
        assert len(new_plans) == 1
        plan_a_new = new_plans[0]
        assert plan_a_new["status"] == "已确认"
        assert plan_a_new["转运日期"] == "2026-09-11"
        assert plan_a_new["运输车辆"] == vehicle
        assert "FLOR-T" in plan_a_new["核准花窗"]
        assert "2026-09-11" in plan_a_new["核准花窗"]

        # 5) 同时提交乙场申请：乙场已有装车记录（已确认计划），同班也来要这辆车。
        plan_b = _new_migration({
            "出发蜂场": "乙场（待转）", "目标蜜源": yi_plant,
            "转运日期": "2026-09-11", "运输车辆": vehicle,
            "关联蜂场": yi_apiary, "关联蜂群": yi_colony,
            "登记编号": f"MIGR-T-B-{yi_apiary}", "负责人": "刘队长",
        })
        # 乙场先准备好自己的已核准花窗，使其只卡在班次冲突上。
        yi_floral = _new_floral(yi_plant, yi_apiary, "2026-09-10", "2026-09-15", status="已确认")
        blocked, block_msg = migration_svc.run_action(int(plan_b["id"]), "排定转场")
        assert blocked is None
        assert "同一班次到期前只给一张计划" in block_msg
        # 乙场单据保持草稿，真正获准的仍是甲场复排出的新计划。
        assert store.find("migration", int(plan_b["id"]))["status"] == "草稿"

        # 6) 再放一张乙场回执，验证待办可接续；并核对「最后一个班次」归属。
        receipt_b, missing = receipt_svc.create_entry({"原计划ID": plan_b["id"]})
        assert receipt_b is not None, f"乙场回执登记失败：{missing}"
        assert receipt_b["status"] == "待复查"

        # 最后一个班次（9/11）只给了甲场复排那张单；乙场单还在待复查待办里。
        confirmed_shift = [
            row for row in store.rows("migration")
            if row.get("运输车辆") == vehicle
            and row.get("转运日期") == "2026-09-11"
            and row.get("status") == "已确认"
        ]
        assert len(confirmed_shift) == 1
        assert confirmed_shift[0]["登记编号"] == plan_a_new["登记编号"]
        assert confirmed_shift[0]["核准花窗"] == plan_a_new["核准花窗"]

        # 前一日（9/10）已发出的车号仍可查，并且保留当时用过的花窗快照。
        earlier = _new_migration({
            "出发蜂场": "甲场（前一班）", "目标蜜源": jia_plant,
            "转运日期": "2026-09-10", "运输车辆": "前一班车-晋A·T99",
            "关联蜂场": jia_apiary, "关联蜂群": jia_colony,
            "登记编号": f"MIGR-T-EARLY-{jia_apiary}", "负责人": "刘队长",
        })
        # 让 9/10 也落入一张已核准花窗后发车。
        early_floral = _new_floral(jia_plant, jia_apiary, "2026-09-08", "2026-09-10", status="已确认")
        sent, sent_msg = migration_svc.run_action(int(earlier["id"]), "排定转场")
        assert sent is not None, sent_msg
        history = store.find("migration", int(earlier["id"]))
        assert history["运输车辆"] == "前一班车-晋A·T99"
        assert history["status"] == "已确认"
        assert store.find("floral_period", early_floral)["登记编号"] in history["核准花窗"]

        # 已复排回执不可再次排车；乙场回执仍可从待办接续。
        duplicate, dup_msg = receipt_svc.run_action(int(receipt["id"]), "重试排车")
        assert duplicate is None
        assert "已复排" in dup_msg
        assert store.find("migration_receipt", int(receipt_b["id"]))["status"] == "待复查"


class TestWindowAndShiftRules:
    """花窗匹配与班次规则的补充用例。"""

    def test_transport_day_must_fall_inside_approved_window(self):
        migration_svc = service_for("migration")
        apiary_id, colony_id = _new_apiary_and_colony("花窗边界测试场", 9)
        plant = f"边界蜜源-{apiary_id}"
        # 已确认花窗 9/5 ~ 9/9，9/10 落在窗口外。
        _new_floral(plant, apiary_id, "2026-09-05", "2026-09-09", status="已确认")

        inside = _new_migration({
            "出发蜂场": "边界场", "目标蜜源": plant, "转运日期": "2026-09-09",
            "运输车辆": f"边界车-{apiary_id}-1",
            "关联蜂场": apiary_id, "关联蜂群": colony_id,
            "登记编号": f"MIGR-EDGE-IN-{apiary_id}", "负责人": "刘队长",
        })
        ok, msg = migration_svc.run_action(int(inside["id"]), "排定转场")
        assert ok is not None, msg
        assert ok["status"] == "已确认"

        outside = _new_migration({
            "出发蜂场": "边界场", "目标蜜源": plant, "转运日期": "2026-09-10",
            "运输车辆": f"边界车-{apiary_id}-2",
            "关联蜂场": apiary_id, "关联蜂群": colony_id,
            "登记编号": f"MIGR-EDGE-OUT-{apiary_id}", "负责人": "刘队长",
        })
        blocked, msg = migration_svc.run_action(int(outside["id"]), "排定转场")
        assert blocked is None
        assert "没有已核准的开放花窗" in msg

    def test_receipt_requires_existing_original_plan(self):
        receipt_svc = service_for("migration_receipt")
        receipt, missing = receipt_svc.create_entry({"原计划ID": 999999})
        assert receipt is None
        assert "不存在或已撤回" in missing[0]

    def test_draft_floral_window_does_not_count_as_approved(self):
        migration_svc = service_for("migration")
        apiary_id, colony_id = _new_apiary_and_colony("草稿花窗测试场", 8)
        plant = f"草稿蜜源-{apiary_id}"
        # 仅有草稿花窗时等同于没有已核准花窗。
        _new_floral(plant, apiary_id, "2026-09-01", "2026-09-30", status="草稿")
        plan = _new_migration({
            "出发蜂场": "草稿花窗场", "目标蜜源": plant, "转运日期": "2026-09-12",
            "运输车辆": f"草稿车-{apiary_id}",
            "关联蜂场": apiary_id, "关联蜂群": colony_id,
            "登记编号": f"MIGR-DRAFT-{apiary_id}", "负责人": "刘队长",
        })
        blocked, msg = migration_svc.run_action(int(plan["id"]), "排定转场")
        assert blocked is None
        assert "暂无已确认的花期记录" in msg
