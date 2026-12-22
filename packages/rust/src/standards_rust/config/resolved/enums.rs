extern crate rustc_abi;
extern crate rustc_attr_ir;

use std::collections::{BTreeSet, HashMap};

use rustc_abi::IntegerType;
use rustc_attr_ir::Attribute;
use rustc_hir::{
    Block, Expr, ExprKind, MatchSource, PatExprKind, PatKind, QPath,
    def::{DefKind, Res},
};
use rustc_middle::ty::{
    AdtDef, Ty, TyCtxt, VariantDiscr, print::with_no_trimmed_paths,
};
use rustc_span::{
    Span,
    def_id::{DefId, LocalDefId},
};

use crate::analysis::{Analysis, Site};

#[derive(Clone, Copy)]
struct Conversion<'tcx> {
    owner: LocalDefId,
    span: Span,
    source: AdtDef<'tcx>,
    destination: AdtDef<'tcx>,
}

pub(crate) fn pairs(analysis: &mut Analysis<'_>) {
    let tcx = analysis.tcx;
    let mut directions = HashMap::<_, (Site, Conversion<'_>)>::new();
    for owner in tcx.hir_body_owners() {
        let Some(conversion) = conversion(tcx, owner) else {
            continue;
        };
        let Some(site) = analysis.site(conversion.span) else {
            continue;
        };
        let direction = (conversion.source.did(), conversion.destination.did());
        let earliest = directions
            .entry(direction)
            .or_insert_with(|| (site.clone(), conversion));
        if (&site, tcx.def_path_hash(owner.to_def_id()))
            < (&earliest.0, tcx.def_path_hash(earliest.1.owner.to_def_id()))
        {
            *earliest = (site, conversion);
        }
    }

    let mut reports = Vec::new();
    let mut serde_traits = None;
    for (&(source, destination), (site, first)) in &directions {
        let Some((other_site, second)) = directions.get(&(destination, source))
        else {
            continue;
        };
        let source_name = name(tcx, source);
        let destination_name = name(tcx, destination);
        if (site, &source_name, tcx.def_path_hash(source))
            > (
                other_site,
                &destination_name,
                tcx.def_path_hash(destination),
            )
        {
            continue;
        }
        let traits =
            serde_traits.get_or_insert_with(|| serialization_traits(tcx));
        if tcx.sess.opts.test && same_decoder(tcx, first, traits) {
            analysis.record((first.owner, first.span), "duplicate-fixture-enum", "Both unit enums have the same derived decoder and exhaustive conversions in both directions. Decode the domain enum directly".into());
        }
        if analysis.mode == crate::analysis::Mode::Inventory {
            reports.push((
                site,
                first,
                pair_message(tcx, first, second, traits),
            ));
        }
    }
    reports.sort_by(|(left, _, text), (right, _, other)| {
        (left, text).cmp(&(right, other))
    });
    let mut grouped_reports = reports.into_iter().peekable();
    while let Some((site, first, mut message)) = grouped_reports.next() {
        while let Some((_, _, text)) =
            grouped_reports.next_if(|(other, _, _)| *other == site)
        {
            message.push('\n');
            message.push_str(&text);
        }
        analysis.record((first.owner, first.span), "enum-pair", message);
    }
}

pub(crate) fn parameter_match(
    tcx: TyCtxt<'_>,
    owner: LocalDefId,
) -> Option<(&rustc_middle::ty::TypeckResults<'_>, &Expr<'_>)> {
    if !matches!(tcx.def_kind(owner), DefKind::Fn | DefKind::AssocFn)
        || !tcx.has_typeck_results(owner)
    {
        return None;
    }
    let body = tcx.hir_body_owned_by(owner);
    let [parameter] = body.params else {
        return None;
    };
    let PatKind::Binding(_, binding, _, None) = parameter.pat.kind else {
        return None;
    };
    let expr = grouped(body.value);
    let ExprKind::Match(scrutinee, _, MatchSource::Normal) = expr.kind else {
        return None;
    };
    let input = grouped(scrutinee);
    let ExprKind::Path(ref path) = input.kind else {
        return None;
    };
    let checked = tcx.typeck_body(body.id());
    if checked.qpath_res(path, input.hir_id) != Res::Local(binding) {
        return None;
    }

    Some((checked, expr))
}

fn conversion(tcx: TyCtxt<'_>, owner: LocalDefId) -> Option<Conversion<'_>> {
    let (checked, expr) = parameter_match(tcx, owner)?;
    let ExprKind::Match(scrutinee, arms, _) = expr.kind else {
        return None;
    };
    let input = grouped(scrutinee);
    let source = unit_enum(checked.expr_ty(input))?;
    let destination = unit_enum(checked.expr_ty(expr))?;
    if source == destination
        || source.variants().len() != destination.variants().len()
        || arms.len() != source.variants().len()
    {
        return None;
    }

    let mut covered = BTreeSet::new();
    for arm in arms {
        if arm.guard.is_some() {
            return None;
        }
        let pattern = pattern_variant(checked, arm.pat)?;
        let output = grouped(arm.body);
        let reference = output_path(output)?;
        let result = checked.qpath_res(reference, output.hir_id);
        let from = variant(tcx, source, pattern)?;
        let to = variant(tcx, destination, result)?;
        if from != to || !covered.insert(from) {
            return None;
        }
    }

    Some(Conversion {
        owner,
        span: expr.span,
        source,
        destination,
    })
}

pub(crate) fn pattern_variant(
    checked: &rustc_middle::ty::TypeckResults<'_>,
    pat: &rustc_hir::Pat<'_>,
) -> Option<Res> {
    if let PatKind::Struct(ref reference, [], None) = pat.kind {
        return Some(checked.qpath_res(reference, pat.hir_id));
    }
    let PatKind::Expr(value) = pat.kind else {
        return None;
    };
    let PatExprKind::Path(ref reference) = value.kind else {
        return None;
    };
    Some(checked.qpath_res(reference, value.hir_id))
}

const fn output_path<'hir>(
    expr: &'hir Expr<'hir>,
) -> Option<&'hir QPath<'hir>> {
    if let ExprKind::Path(ref path) = expr.kind {
        return Some(path);
    }
    let ExprKind::Struct(path, [], rustc_hir::StructTailExpr::None) = expr.kind
    else {
        return None;
    };
    Some(path)
}

pub(crate) const fn grouped<'hir>(
    mut expr: &'hir Expr<'hir>,
) -> &'hir Expr<'hir> {
    loop {
        if let ExprKind::Block(
            Block {
                stmts: [],
                expr: Some(inner),
                ..
            },
            None,
        ) = expr.kind
        {
            expr = inner;
        } else if let ExprKind::DropTemps(temporary) = expr.kind {
            expr = temporary;
        } else {
            return expr;
        }
    }
}

pub(crate) fn unit_enum(ty: Ty<'_>) -> Option<AdtDef<'_>> {
    let rustc_middle::ty::Adt(adt, args) = *ty.kind() else {
        return None;
    };
    if adt.is_enum()
        && args.is_empty()
        && !adt.variants().is_empty()
        && adt.variants().iter().all(|variant| {
            variant.fields.is_empty()
                && matches!(variant.discr, VariantDiscr::Relative(_))
        })
    {
        Some(adt)
    } else {
        None
    }
}

pub(crate) fn variant(
    tcx: TyCtxt<'_>,
    adt: AdtDef<'_>,
    resolved: Res,
) -> Option<rustc_span::Symbol> {
    let def = if let Res::Def(DefKind::Ctor(..), ctor) = resolved {
        tcx.parent(ctor)
    } else if let Res::Def(DefKind::Variant, variant) = resolved {
        variant
    } else {
        return None;
    };
    adt.variants()
        .iter()
        .find(|variant| variant.def_id == def)
        .map(|variant| variant.name)
}

fn name(tcx: TyCtxt<'_>, def: DefId) -> String {
    with_no_trimmed_paths!(tcx.def_path_str(def))
}

pub(crate) fn location(tcx: TyCtxt<'_>, span: Span) -> String {
    tcx.sess
        .source_map()
        .span_to_diagnostic_string(span.source_callsite())
}

fn same_decoder<'tcx>(
    tcx: TyCtxt<'tcx>,
    pair: &Conversion<'tcx>,
    traits: &[DefId],
) -> bool {
    let names = |adt: AdtDef<'tcx>| adt.variants().iter().map(|v| v.name);
    names(pair.source).eq(names(pair.destination))
        && [pair.source, pair.destination].into_iter().all(|adt| {
            serialization_impls(tcx, adt, traits)
                .contains("derive(serde::Deserialize)")
                && serialization_attributes(tcx, adt.did()).next().is_none()
                && adt.variants().iter().all(|v| {
                    serialization_attributes(tcx, v.def_id).next().is_none()
                })
        })
}

fn pair_message<'tcx>(
    tcx: TyCtxt<'tcx>,
    first: &Conversion<'tcx>,
    second: &Conversion<'tcx>,
    serde_traits: &[DefId],
) -> String {
    let left = definition(tcx, first.source, serde_traits);
    let right = definition(tcx, first.destination, serde_traits);
    let forward = location(tcx, first.span);
    let reverse = location(tcx, second.span);
    let order = first.source.variants().iter().map(|variant| variant.name);
    let other_order = first
        .destination
        .variants()
        .iter()
        .map(|variant| variant.name);
    let order_note = if order.eq(other_order) {
        "Declaration order is identical."
    } else {
        "Declaration order differs."
    };
    let first_name = name(tcx, first.owner.to_def_id());
    let second_name = name(tcx, second.owner.to_def_id());
    format!(
        "Complete two-way name-preserving enum conversion. {order_note}\n\
         {left}\n{right}\n{first_name} at {forward}\n{second_name} at {reverse}"
    )
}

fn definition<'tcx>(
    tcx: TyCtxt<'tcx>,
    adt: AdtDef<'tcx>,
    serde_traits: &[DefId],
) -> String {
    let name = name(tcx, adt.did());
    let site = location(tcx, tcx.def_span(adt.did()));
    let variants = adt
        .variants()
        .iter()
        .map(|variant| variant.name.to_string())
        .collect::<Vec<_>>()
        .join(", ");
    let mut attributes = representation(adt);
    attributes.extend(serialization_impls(tcx, adt, serde_traits));
    attributes.extend(serialization_attributes(tcx, adt.did()));
    for variant in adt.variants() {
        attributes.extend(
            serialization_attributes(tcx, variant.def_id)
                .map(|attr| format!("{} {attr}", variant.name)),
        );
    }
    if attributes.is_empty() {
        format!("{name} at {site} [{variants}]")
    } else {
        format!("{name} at {site} [{variants}] ({})", attributes.join(", "))
    }
}

fn representation(adt: AdtDef<'_>) -> Vec<String> {
    let repr = adt.repr();
    let mut arguments = Vec::new();
    if repr.c() {
        arguments.push("C".to_string());
    }
    if repr.transparent() {
        arguments.push("transparent".to_string());
    }
    if let Some(int) = repr.int {
        let prefix = if int.is_signed() { "i" } else { "u" };
        arguments.push(match int {
            IntegerType::Pointer(_) => format!("{prefix}size"),
            IntegerType::Fixed(size, _) => {
                format!("{prefix}{}", size.size().bits())
            }
        });
    }
    if let Some(align) = repr.align {
        arguments.push(format!("align({})", align.bytes()));
    }
    if arguments.is_empty() {
        Vec::new()
    } else {
        vec![format!("repr({})", arguments.join(", "))]
    }
}

pub(crate) fn serialization_traits(tcx: TyCtxt<'_>) -> Vec<DefId> {
    tcx.crates(())
        .iter()
        .filter(|&&krate| {
            matches!(tcx.crate_name(krate).as_str(), "serde" | "serde_core")
        })
        .flat_map(|&krate| tcx.traits(krate).iter().copied())
        .filter(|&def| {
            matches!(tcx.item_name(def).as_str(), "Serialize" | "Deserialize")
        })
        .collect()
}

pub(crate) fn serialization_impls<'tcx>(
    tcx: TyCtxt<'tcx>,
    adt: AdtDef<'tcx>,
    traits: &[DefId],
) -> BTreeSet<String> {
    let mut labels = BTreeSet::new();
    let ty = tcx
        .type_of(adt.did())
        .instantiate_identity()
        .skip_norm_wip();
    for &trait_id in traits {
        tcx.for_each_relevant_impl(trait_id, ty, |implementation| {
            labels.extend(serialization_label(
                tcx,
                ty,
                trait_id,
                implementation,
            ));
        });
    }
    labels
}

fn serialization_label<'tcx>(
    tcx: TyCtxt<'tcx>,
    ty: Ty<'tcx>,
    trait_id: DefId,
    implementation: DefId,
) -> Option<String> {
    let self_ty = tcx
        .type_of(implementation)
        .instantiate_identity()
        .skip_norm_wip();
    if self_ty != ty {
        return None;
    }
    let name = tcx.item_name(trait_id);
    if tcx.is_automatically_derived(implementation) {
        return Some(format!("derive(serde::{name})"));
    }
    Some(format!("impl serde::{name}"))
}

#[expect(
    deprecated,
    reason = "Derive helpers require inspecting unparsed attributes."
)]
pub(crate) fn serde_spans(
    tcx: TyCtxt<'_>,
    def: DefId,
) -> impl Iterator<Item = Span> + '_ {
    tcx.get_all_attrs(def).iter().filter_map(move |attr| {
        let Attribute::DeriveHelper(item) = attr else {
            return None;
        };
        if item.path.to_string() != "serde" {
            return None;
        }
        Some(item.span)
    })
}

fn serialization_attributes(
    tcx: TyCtxt<'_>,
    def: DefId,
) -> impl Iterator<Item = String> + '_ {
    serde_spans(tcx, def).map(move |span| {
        match tcx.sess.source_map().span_to_snippet(span) {
            Ok(snippet) => snippet,
            Err(_) => {
                format!("serde attribute at {}", location(tcx, span))
            }
        }
    })
}
