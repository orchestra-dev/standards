use rustc_hir::{
    Expr, ExprKind, GenericBound, GenericParamKind, HirId, PatKind,
    PredicateOrigin, WherePredicateKind,
    def::{DefKind, Res},
};
use rustc_middle::ty::{self, Ty, TyCtxt};
use rustc_span::{
    SourceFileHash, SourceFileHashAlgorithm, Span, Symbol,
    def_id::{CrateNum, DefId, LocalDefId},
    hygiene::{ExpnKind, MacroKind},
    sym,
};
use std::collections::BTreeMap;

use crate::analysis::{Analysis, Body, Call};

pub(crate) const PROTOCOL: &str = "derived-serde-protocol";

#[derive(Clone, Copy)]
enum Direction {
    Encode,
    Decode,
}

#[derive(Clone, Copy)]
pub(crate) struct Derived {
    parameter: HirId,
    direction: Direction,
    protocol: DefId,
}

fn serde_exports(
    tcx: TyCtxt<'_>,
    krate: CrateNum,
    name: Symbol,
    def: DefId,
) -> bool {
    tcx.module_children(krate.as_def_id()).iter().any(|item| {
        item.ident.name == name && item.res.opt_def_id() == Some(def)
    })
}

fn exported_protocol(
    tcx: TyCtxt<'_>,
    krate: CrateNum,
    name: Symbol,
) -> Option<DefId> {
    tcx.module_children(krate.as_def_id())
        .iter()
        .find_map(|item| {
            let Res::Def(DefKind::Trait, definition) = item.res else {
                return None;
            };
            if item.ident.name == name {
                Some(definition)
            } else {
                None
            }
        })
}

pub(crate) fn derived(tcx: TyCtxt<'_>, owner: LocalDefId) -> Option<Derived> {
    if tcx.def_kind(owner) != DefKind::AssocFn {
        return None;
    }
    let span = tcx.def_span(owner);
    if !span.from_expansion() {
        return None;
    }
    let method = tcx.associated_item(owner).trait_item_def_id()?;
    let witness = tcx.trait_of_assoc(method)?;
    let name = tcx.item_name(witness);
    let (direction, protocol_spelling) =
        match (name.as_str(), tcx.item_name(method).as_str()) {
            ("Serialize", "serialize") => (Direction::Encode, "Serializer"),
            ("Deserialize", "deserialize") => {
                (Direction::Decode, "Deserializer")
            }
            _ => return None,
        };
    let expansion = span.ctxt().outer_expn_data();
    let ExpnKind::Macro(MacroKind::Derive, _) = expansion.kind else {
        return None;
    };
    let derive = expansion.macro_def_id?;
    if derive.is_local()
        || tcx.crate_name(derive.krate).as_str() != "serde_derive"
        || tcx.item_name(derive) != name
    {
        return None;
    }
    let protocol_name = Symbol::intern(protocol_spelling);
    let body = tcx.hir_body_owned_by(owner);
    let PatKind::Binding(_, parameter, _, None) = body.params.last()?.pat.kind
    else {
        return None;
    };
    let protocol = tcx.crates(()).iter().find_map(|&krate| {
        if tcx.crate_name(krate).as_str() != "serde"
            || !serde_exports(tcx, krate, name, derive)
            || !serde_exports(tcx, krate, name, witness)
        {
            return None;
        }
        exported_protocol(tcx, krate, protocol_name)
    })?;
    Some(Derived {
        parameter,
        direction,
        protocol,
    })
}

#[derive(Clone, Copy)]
struct Protocol<'tcx> {
    parameter: Ty<'tcx>,
    definition: DefId,
}

impl<'tcx> Protocol<'tcx> {
    fn is_projection(
        self,
        tcx: TyCtxt<'tcx>,
        value: Ty<'tcx>,
        name: Symbol,
    ) -> bool {
        let ty::Alias(_, alias) = value.kind() else {
            return false;
        };
        let ty::AliasTyKind::Projection { def_id } = alias.kind else {
            return false;
        };
        tcx.trait_of_assoc(def_id) == Some(self.definition)
            && tcx.item_name(def_id) == name
            && alias.args.type_at(0) == self.parameter
    }
}

fn protocol_parameter(
    tcx: TyCtxt<'_>,
    hook: LocalDefId,
    input: Ty<'_>,
    protocol: DefId,
) -> Option<Span> {
    let ty::Param(parameter) = input.kind() else {
        return None;
    };
    let definition = tcx
        .generics_of(hook)
        .param_at(parameter.index as usize, tcx)
        .def_id;
    let generics = tcx.hir_node_by_def_id(hook).generics()?;
    if generics
        .predicates
        .iter()
        .any(|predicate| predicate.kind.in_where_clause())
    {
        return None;
    }
    let declaration = generics
        .params
        .iter()
        .find(|item| item.def_id.to_def_id() == definition)?;
    let GenericParamKind::Type {
        default: None,
        synthetic: false,
    } = declaration.kind
    else {
        return None;
    };
    let mut predicates = generics.predicates.iter().filter(|predicate| {
        matches!(predicate.kind, WherePredicateKind::BoundPredicate(bound) if bound.is_param_bound(definition))
    });
    let predicate = predicates.next()?;
    let WherePredicateKind::BoundPredicate(bound) = predicate.kind else {
        return None;
    };
    let [GenericBound::Trait(reference)] = bound.bounds else {
        return None;
    };
    if predicates.next().is_none()
        && bound.origin == PredicateOrigin::GenericParam
        && reference.trait_ref.trait_def_id() == Some(protocol)
        && !declaration.span.from_expansion()
        && !predicate.span.from_expansion()
        && declaration.span.hi() <= predicate.span.lo()
    {
        Some(declaration.span.to(predicate.span))
    } else {
        None
    }
}

fn is_local_hook(tcx: TyCtxt<'_>, hook: LocalDefId) -> bool {
    let kind = tcx.def_kind(hook);
    let DefKind::AssocFn = kind else {
        return kind == DefKind::Fn;
    };
    let Some(implementation) = tcx.impl_of_assoc(hook.to_def_id()) else {
        return false;
    };
    tcx.impl_opt_trait_ref(implementation).is_none()
}

fn linked_hook<'tcx>(
    body: &Body<'_, 'tcx>,
    derived: Derived,
    expr: &Expr<'tcx>,
    call: &Call<'tcx>,
) -> Option<(LocalDefId, Span)> {
    let ExprKind::Call(callee, _) = expr.kind else {
        return None;
    };
    if !matches!(callee.kind, ExprKind::Path(_)) {
        return None;
    }
    let argument = call.args.last()?;
    let ExprKind::Path(ref path) = argument.kind else {
        return None;
    };
    let checked = body.checked;
    if checked.qpath_res(path, argument.hir_id) != Res::Local(derived.parameter)
        || !checked.expr_adjustments(argument).is_empty()
    {
        return None;
    }
    let hook = call.def.as_local()?;
    let tcx = body.analysis.tcx;
    if !is_local_hook(tcx, hook) || tcx.def_span(hook).from_expansion() {
        return None;
    }
    let signature = tcx.fn_sig(hook).instantiate_identity().skip_binder();
    let input = *signature.inputs().last()?;
    let declaration = protocol_parameter(tcx, hook, input, derived.protocol)?;
    let ty::Adt(result, arguments) = signature.output().kind() else {
        return None;
    };
    let protocol = Protocol {
        parameter: input,
        definition: derived.protocol,
    };
    if !tcx.is_diagnostic_item(sym::Result, result.did())
        || !protocol.is_projection(
            tcx,
            arguments.type_at(1),
            Symbol::intern("Error"),
        )
        || matches!(derived.direction, Direction::Encode)
            && !protocol.is_projection(tcx, arguments.type_at(0), sym::Ok)
    {
        return None;
    }
    Some((hook, declaration))
}

pub(crate) fn inspect<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &Expr<'tcx>,
    call: &Call<'tcx>,
) {
    let Some(derived) = body.derived_protocol else {
        return;
    };
    let Some((hook, span)) = linked_hook(body, derived, expr, call) else {
        return;
    };
    let direction = match derived.direction {
        Direction::Encode => "serialize",
        Direction::Decode => "deserialize",
    };
    body.analysis
        .record((hook, span), PROTOCOL, direction.to_owned());
}

fn source_digest(source: &str) -> Option<String> {
    let hash = SourceFileHash::new_in_memory(
        SourceFileHashAlgorithm::Sha256,
        source.as_bytes(),
    );
    hash.to_string().strip_prefix("sha256=").map(str::to_owned)
}

pub(crate) fn source_hashes(
    analysis: &Analysis<'_>,
) -> BTreeMap<std::path::PathBuf, Option<String>> {
    let source_map = analysis.tcx.sess.source_map();
    let Some(cwd) = source_map.working_dir().local_path() else {
        return BTreeMap::new();
    };
    let has_proof = analysis.has_derived_protocol();
    source_map
        .files()
        .iter()
        .filter_map(|file| {
            let path = cwd.join(file.name.clone().into_local_path()?);
            if file.cnum != rustc_span::def_id::LOCAL_CRATE
                || path.extension()? != "rs"
            {
                return None;
            }
            let digest = if has_proof && file.normalized_pos.is_empty() {
                file.src.as_deref().and_then(|source| source_digest(source))
            } else {
                None
            };
            Some((path, digest))
        })
        .collect()
}
