"""Product features for tests: rows as the pipeline's tables hold them."""

from __future__ import annotations

from app.taxonomy.features import FeatureOptionRow, FeatureRow, ProductFeatures, build_features


def _options(**values: str) -> tuple[FeatureOptionRow, ...]:
    return tuple(FeatureOptionRow(value=v.replace("_", "-"), arabic=a) for v, a in values.items())


FEATURE_ROWS: tuple[FeatureRow, ...] = (
    FeatureRow(
        kind="bed",
        name="headboard_type",
        type="enum",
        arabic="نوع اللوح الأمامي",
        is_filter=True,
        options=_options(tufted="مبطن بأزرار", panel="لوح", winged="مجنح"),
    ),
    FeatureRow(kind="bed", name="storage", type="boolean", arabic="تخزين", is_filter=True),
    FeatureRow(kind="bed", name="slat_count", type="number", arabic="عدد الألواح"),
    FeatureRow(
        kind="sofa",
        name="arm_style",
        type="enum",
        arabic="شكل الذراع",
        is_filter=True,
        options=_options(rolled="ملفوف", track="مستقيم"),
    ),
    FeatureRow(
        kind="sofa-set",
        name="arm_style",
        type="enum",
        arabic="شكل الذراع",
        is_filter=True,
        options=_options(rolled="ملفوف", winged="مجنح"),
    ),
    FeatureRow(kind="sofa", name="removable_covers", type="boolean", arabic="أغطية قابلة للإزالة"),
)


def features() -> ProductFeatures:
    return build_features(FEATURE_ROWS, [])
