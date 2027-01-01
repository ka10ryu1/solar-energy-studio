"""取り込みの画面に出す文字を組み立てる。"""

from datetime import timedelta

from solar_energy_studio.analytics.periods import Period
from solar_energy_studio.csv_files.content import CsvError, Problem
from solar_energy_studio.gui.text import format_hours_period
from solar_energy_studio.importing import CheckedFile
from solar_energy_studio.models import JST, SOURCE_LABELS
from solar_energy_studio.storage.imports import Caution, ImportPlan


def describe_file(checked: CheckedFile) -> list[tuple[str, str]]:
    """確認画面に出す、ファイルの内容と取り込むと変わる数を、項目の名前と値の組で返す。"""
    data, plan = checked.data, checked.review.plan
    starts = [reading.start_at for reading in data.readings]
    period = Period(min(starts), max(starts) + timedelta(minutes=data.interval_minutes))
    modified_at = data.file_modified_at
    return [
        ("取り込み先", SOURCE_LABELS[data.source_kind]),
        ("ファイル", data.file_name or "名前なし"),
        (
            "更新日時",
            "不明（取り込み済みのデータより新しいかを確認できません）"
            if modified_at is None
            else f"{modified_at.astimezone(JST):%Y/%m/%d %H:%M}",
        ),
        ("期間", format_hours_period(period)),
        ("計測値の行", f"{len(starts):,} 行（{data.interval_minutes} 分ごと）"),
        ("加わる行", f"{plan.added_rows:,} 行"),
        ("取り込み済みと重なる行", f"{len(starts) - plan.added_rows:,} 行"),
        *_count_values(plan, "変わる値", "欠損が埋まる値", "空欄のため残す値"),
    ]


def describe_cautions(checked: CheckedFile) -> list[str]:
    """確認画面に出す注意を返す。"""
    plan, cautions = checked.review.plan, checked.review.cautions
    overwritten = f"取り込み済みの値が {plan.overwritten_values:,} 件変わります。"
    notes: list[str] = []
    if Caution.OLDER_FILE in cautions:
        notes.append(
            f"取り込み済みのファイルより、更新日時が古いファイルです。{overwritten}古い値に戻る可能性があります。"
        )

    if Caution.UNKNOWN_AGE in cautions:
        unknown = (
            "このファイルの更新日時が分からず"
            if checked.data.file_modified_at is None
            else "取り込み済みのファイルに、更新日時の分からないものがあり"
        )
        notes.append(f"{unknown}、取り込み済みの値より新しいかを確認できません。{overwritten}")

    if Caution.SAME_FILE in cautions:
        # 前に取り込んだときにはこのファイルの値になったため、今違う値は、その後に変わったものだけである
        returned = f"その後に変わった値 {plan.overwritten_values:,} 件が、このファイルの値に戻ります。"
        notes.append(f"同じ内容のファイルを、すでに取り込んでいます。{returned if plan.overwritten_values else ''}")

    if checked.may_be_cut:
        notes.append(
            "ファイルの最後に改行がありません。最後の行が途中で切れていないか、元のファイルを確かめてください。"
        )

    return notes


def describe_result(plan: ImportPlan) -> list[tuple[str, str]]:
    """実際に保存した数を、項目の名前と値の組で返す。"""
    return [
        ("加わった行", f"{plan.added_rows:,} 行"),
        *_count_values(plan, "変わった値", "欠損が埋まった値", "空欄のため残した値"),
    ]


def describe_problem(problem: Problem) -> str:
    """誤りの場所と理由を返す。"""
    return problem.reason if problem.line is None else f"{problem.line:,} 行目　{problem.reason}"


def describe_problem_count(error: CsvError) -> str:
    """誤りの総数を返す。一覧に出していないものがあれば、そのことも書く。"""
    listed = len(error.problems)
    total = f"誤りが {error.total:,} 件あります。"
    return total if listed == error.total else f"{total}そのうち、先頭の {listed} 件を表示します。"


def _count_values(plan: ImportPlan, overwritten: str, filled: str, kept: str) -> list[tuple[str, str]]:
    return [
        (overwritten, f"{plan.overwritten_values:,} 件"),
        (filled, f"{plan.changed_values - plan.overwritten_values:,} 件"),
        (kept, f"{plan.kept_values:,} 件"),
    ]
