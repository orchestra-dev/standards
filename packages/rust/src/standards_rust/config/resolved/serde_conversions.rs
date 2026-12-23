use std::path::{Path, PathBuf};

use rustc_hir::{
    Expr, ExprKind, ItemKind, Node, PatKind,
    def::{DefKind, Res},
};
use rustc_middle::ty::{
    self, GenericArgs, Ty, TyCtxt, TypeckResults, print::with_no_trimmed_paths,
};
use rustc_span::{
    SourceFileHash, SourceFileHashAlgorithm, Span, Symbol,
    def_id::{DefId, LOCAL_CRATE, LocalDefId},
    hygiene::{ExpnKind, MacroKind},
    sym,
};

use crate::analysis::{Analysis, Call};

#[derive(Clone, Copy, Eq, PartialEq, serde::Serialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Direction {
    From,
    TryFrom,
    IntoViaFrom,
}

#[derive(Eq, PartialEq, serde::Serialize)]
pub(crate) struct Evidence {
    pub(crate) implementation: crate::analysis::Site,
    method: crate::analysis::Site,
    error: Option<crate::analysis::Site>,
    derive: crate::analysis::Site,
    direction: Direction,
    source_type: String,
    target_type: String,
}

#[derive(Clone, Copy)]
struct Operation<'tcx> {
    direction: Direction,
    method: DefId,
    args: GenericArgs<'tcx>,
}

enum DeriveKind {
    Serialize,
    Deserialize,
}

struct Derived<'tcx> {
    body: LocalDefId,
    target: Ty<'tcx>,
    span: Span,
    macro_id: DefId,
    serde_method: DefId,
    kind: DeriveKind,
}

fn standard(tcx: TyCtxt<'_>, operation: &str, method: DefId) -> bool {
    let Some(trait_id) = tcx.trait_of_assoc(method) else {
        return false;
    };
    let diagnostic = Symbol::intern(operation);
    tcx.is_diagnostic_item(diagnostic, trait_id)
        && matches!(tcx.def_kind(method), DefKind::AssocFn)
}

fn exports_pair(
    tcx: TyCtxt<'_>,
    krate: rustc_span::def_id::CrateNum,
    name: Symbol,
    ids: [DefId; 2],
) -> bool {
    let exports = tcx.module_children(krate.as_def_id());
    ids.into_iter().all(|expected| {
        exports.iter().any(|child| {
            child.ident.name == name && child.res.opt_def_id() == Some(expected)
        })
    })
}

fn origin(
    tcx: TyCtxt<'_>,
    span: Span,
    name: Symbol,
    serde_trait: DefId,
) -> Option<DefId> {
    let expansion = span.ctxt().outer_expn_data();
    let ExpnKind::Macro(MacroKind::Derive, _) = expansion.kind else {
        return None;
    };
    let id = expansion.macro_def_id?;
    if id.is_local()
        || tcx.crate_name(id.krate).as_str() != "serde_derive"
        || tcx.item_name(id) != name
    {
        return None;
    }
    let exported = tcx
        .crates(())
        .iter()
        .filter(|&&krate| tcx.crate_name(krate).as_str() == "serde")
        .any(|&krate| exports_pair(tcx, krate, name, [id, serde_trait]));
    if exported { Some(id) } else { None }
}

fn derived(tcx: TyCtxt<'_>, owner: LocalDefId) -> Option<Derived<'_>> {
    let span = tcx.def_span(owner);
    if !span.from_expansion() || tcx.def_kind(owner) != DefKind::AssocFn {
        return None;
    }
    let member = tcx.associated_item(owner);
    let required = member.trait_item_def_id()?;
    let serde_trait = tcx.trait_of_assoc(required)?;
    let name = tcx.item_name(serde_trait);
    let kind = match (name.as_str(), tcx.item_name(required).as_str()) {
        ("Serialize", "serialize") => DeriveKind::Serialize,
        ("Deserialize", "deserialize") => DeriveKind::Deserialize,
        _ => return None,
    };
    if serde_trait.is_local()
        || !matches!(
            tcx.crate_name(serde_trait.krate).as_str(),
            "serde" | "serde_core"
        )
    {
        return None;
    }
    let macro_id = origin(tcx, span, name, serde_trait)?;
    let implementation = tcx.impl_of_assoc(owner.to_def_id())?;
    let target = tcx
        .impl_opt_trait_ref(implementation)?
        .instantiate_identity()
        .skip_norm_wip()
        .self_ty();
    if !matches!(target.kind(), ty::Adt(adt, _) if adt.did().is_local()) {
        return None;
    }
    Some(Derived {
        body: owner,
        target: tcx.erase_and_anonymize_regions(target),
        span: span.source_callsite(),
        macro_id,
        serde_method: required,
        kind,
    })
}

fn fn_item<'tcx>(
    checked: &TypeckResults<'tcx>,
    value: &Expr<'_>,
) -> Option<(DefId, GenericArgs<'tcx>)> {
    let ty::FnDef(method, args) = *checked.expr_ty(value).kind() else {
        return None;
    };
    Some((method, args.skip_binder()))
}

fn resolve<'tcx>(
    tcx: TyCtxt<'tcx>,
    env: ty::TypingEnv<'tcx>,
    method: DefId,
    args: GenericArgs<'tcx>,
) -> Option<ty::Instance<'tcx>> {
    let instance = ty::Instance::try_resolve(tcx, env, method, args).ok()??;
    if !matches!(instance.def, ty::InstanceKind::Item(_))
        || tcx.associated_item(instance.def_id()).trait_item_def_id()
            != Some(method)
    {
        return None;
    }
    Some(instance)
}

fn from_method(tcx: TyCtxt<'_>) -> Option<DefId> {
    let trait_id = tcx.get_diagnostic_item(sym::From)?;
    tcx.associated_item_def_ids(trait_id)
        .iter()
        .copied()
        .find(|&id| {
            tcx.def_kind(id) == DefKind::AssocFn
                && tcx.item_name(id).as_str() == "from"
        })
}

fn selected<'tcx>(
    tcx: TyCtxt<'tcx>,
    derived: &Derived<'tcx>,
    operation: Operation<'tcx>,
) -> Option<ty::Instance<'tcx>> {
    let env = ty::TypingEnv::post_typeck_through_borrowck(tcx, derived.body);
    let instance = resolve(tcx, env, operation.method, operation.args)?;
    if operation.direction != Direction::IntoViaFrom {
        return Some(instance);
    }
    let implementation = tcx.impl_of_assoc(instance.def_id())?;
    let reference = tcx
        .impl_opt_trait_ref(implementation)?
        .instantiate_identity()
        .skip_norm_wip();
    let (ty::Param(input), ty::Param(output)) =
        (reference.self_ty().kind(), reference.args.type_at(1).kind())
    else {
        return None;
    };
    let source = operation.args.type_at(usize::try_from(input.index).ok()?);
    let target = operation.args.type_at(usize::try_from(output.index).ok()?);
    if implementation.krate != tcx.get_diagnostic_item(sym::From)?.krate
        || source != operation.args.type_at(0)
        || target != operation.args.type_at(1)
    {
        return None;
    }
    resolve(
        tcx,
        env,
        from_method(tcx)?,
        tcx.mk_args(&[target.into(), source.into()]),
    )
}

#[derive(serde::Serialize)]
pub(crate) struct Source {
    path: PathBuf,
    sha256: String,
}

pub(crate) fn sources(tcx: TyCtxt<'_>, cwd: &Path) -> Vec<Source> {
    tcx.sess
        .source_map()
        .files()
        .iter()
        .filter(|file| file.cnum == LOCAL_CRATE)
        .filter_map(|file| {
            let path = cwd.join(file.name.clone().into_local_path()?);
            if path.extension()? != "rs" {
                return None;
            }
            let source = file.src.as_ref()?;
            let hash = SourceFileHash::new_in_memory(
                SourceFileHashAlgorithm::Sha256,
                source.as_bytes(),
            );
            Some(Source {
                path,
                sha256: hash.to_string().strip_prefix("sha256=")?.to_owned(),
            })
        })
        .collect()
}

fn exact_site(
    analysis: &Analysis<'_>,
    span: Span,
) -> Option<crate::analysis::Site> {
    if span.from_expansion() {
        return None;
    }
    analysis.site(span)
}

fn evidence<'tcx>(
    analysis: &Analysis<'tcx>,
    derived: &Derived<'tcx>,
    operation: Operation<'tcx>,
) -> Option<Evidence> {
    let tcx = analysis.tcx;
    let [domain_arg, wire_arg] = operation.args.as_slice() else {
        return None;
    };
    let domain = domain_arg.as_type()?;
    let wire = wire_arg.as_type()?;
    let (source, target) = if operation.direction == Direction::IntoViaFrom {
        (domain, wire)
    } else {
        (wire, domain)
    };
    if tcx.erase_and_anonymize_regions(domain) != derived.target
        || tcx.erase_and_anonymize_regions(wire) == derived.target
    {
        return None;
    }
    let method_id = selected(tcx, derived, operation)?.def_id().as_local()?;
    let impl_id = tcx.impl_of_assoc(method_id.to_def_id())?.as_local()?;
    let Node::Item(declaration) = tcx.hir_node_by_def_id(impl_id) else {
        return None;
    };
    let ItemKind::Impl(item) = declaration.kind else {
        return None;
    };
    let trait_span = item.of_trait?.trait_ref.path.span;
    let implementation = exact_site(analysis, trait_span)?;
    let method = exact_site(analysis, tcx.def_span(method_id))?;
    let error = if operation.direction == Direction::TryFrom {
        let trait_id = tcx.get_diagnostic_item(sym::TryFrom)?;
        let required =
            tcx.associated_item_def_ids(trait_id).iter().copied().find(
                |&id| {
                    tcx.def_kind(id) == DefKind::AssocTy
                        && tcx.item_name(id).as_str() == "Error"
                },
            )?;
        let member = item.items.iter().find(|member| {
            tcx.def_kind(member.owner_id) == DefKind::AssocTy
                && tcx.associated_item(member.owner_id).trait_item_def_id()
                    == Some(required)
        })?;
        Some(exact_site(analysis, tcx.hir_impl_item(*member).span)?)
    } else {
        None
    };
    Some(Evidence {
        implementation,
        method,
        error,
        derive: analysis.site(derived.span)?,
        direction: operation.direction,
        source_type: with_no_trimmed_paths!(source.to_string()),
        target_type: with_no_trimmed_paths!(target.to_string()),
    })
}

fn generated(expr: &Expr<'_>, derived: &Derived<'_>) -> bool {
    expr.span.ctxt().outer_expn_data().macro_def_id == Some(derived.macro_id)
}

const fn operands<'tcx>(
    call: &Call<'tcx>,
) -> Option<(&'tcx Expr<'tcx>, &'tcx Expr<'tcx>)> {
    match (call.receiver, call.args) {
        (Some(receiver), [arg]) | (None, [receiver, arg]) => {
            Some((receiver, arg))
        }
        _ => None,
    }
}

fn decode<'tcx>(
    tcx: TyCtxt<'tcx>,
    derived: &Derived<'tcx>,
    checked: &TypeckResults<'tcx>,
    root: &'tcx Expr<'tcx>,
) -> Option<Operation<'tcx>> {
    let call = Call::resolved(checked, root)?;
    let (source, convert) = operands(&call)?;
    let ExprKind::Call(deserializer, [_]) = source.kind else {
        return None;
    };
    let (decoder, decoding) = fn_item(checked, deserializer)?;
    if !generated(source, derived) || decoder != derived.serde_method {
        return None;
    }
    let wire = decoding.get(0)?.as_type()?;
    let (direction, method, args) = if call.inherent(tcx, sym::Result, sym::map)
    {
        let (method, args) = fn_item(checked, convert)?;
        (Direction::From, method, args)
    } else if call.inherent(tcx, sym::Result, Symbol::intern("and_then")) {
        let ExprKind::Closure(closure) = convert.kind else {
            return None;
        };
        let body = tcx.hir_body(closure.body);
        let [parameter] = body.params else {
            return None;
        };
        let PatKind::Binding(_, binding, _, None) = parameter.pat.kind else {
            return None;
        };
        let map_error = Call::resolved(checked, body.value.peel_blocks())?;
        let (result, _) = operands(&map_error)?;
        if !map_error.inherent(tcx, sym::Result, Symbol::intern("map_err"))
            || !generated(result, derived)
        {
            return None;
        }
        let ExprKind::Call(callee, [input]) = result.kind else {
            return None;
        };
        let ExprKind::Path(ref path) = input.kind else {
            return None;
        };
        if checked.qpath_res(path, input.hir_id) != Res::Local(binding) {
            return None;
        }
        let (method, args) = fn_item(checked, callee)?;
        (Direction::TryFrom, method, args)
    } else {
        return None;
    };
    let family = if direction == Direction::From {
        "From"
    } else {
        "TryFrom"
    };
    if !standard(tcx, family, method)
        || tcx.erase_and_anonymize_regions(args.get(1)?.as_type()?)
            != tcx.erase_and_anonymize_regions(wire)
    {
        return None;
    }
    Some(Operation {
        direction,
        method,
        args,
    })
}

fn encode<'tcx>(
    tcx: TyCtxt<'tcx>,
    derived: &Derived<'tcx>,
    checked: &TypeckResults<'tcx>,
    root: &'tcx Expr<'tcx>,
) -> Option<Operation<'tcx>> {
    let ExprKind::Call(serializer, [output, _]) = root.kind else {
        return None;
    };
    let (encoder, encoding) = fn_item(checked, serializer)?;
    if encoder != derived.serde_method {
        return None;
    }
    let wire = encoding.get(0)?.as_type()?;
    let ExprKind::AddrOf(_, _, conversion) = output.kind else {
        return None;
    };
    let ExprKind::Call(callee, [_]) = conversion.kind else {
        return None;
    };
    let (method, args) = fn_item(checked, callee)?;
    if !generated(conversion, derived)
        || !standard(tcx, "Into", method)
        || tcx.erase_and_anonymize_regions(args.get(1)?.as_type()?)
            != tcx.erase_and_anonymize_regions(wire)
    {
        return None;
    }
    Some(Operation {
        direction: Direction::IntoViaFrom,
        method,
        args,
    })
}

pub(crate) fn inspect(analysis: &mut Analysis<'_>, owner: LocalDefId) {
    let tcx = analysis.tcx;
    let Some(derived) = derived(tcx, owner) else {
        return;
    };
    let body = tcx.hir_body_owned_by(owner);
    let checked = tcx.typeck_body(body.id());
    let root = body.value.peel_blocks();
    if !generated(root, &derived) {
        return;
    }
    let conversion = match derived.kind {
        DeriveKind::Serialize => encode(tcx, &derived, checked, root),
        DeriveKind::Deserialize => decode(tcx, &derived, checked, root),
    };
    if let Some(operation) = conversion
        && let Some(proof) = evidence(analysis, &derived, operation)
        && !analysis.serde_conversions.contains(&proof)
    {
        analysis.serde_conversions.push(proof);
    }
}
