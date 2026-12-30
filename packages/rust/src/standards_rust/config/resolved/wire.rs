use rustc_hir::{
    Expr, ExprKind, MatchSource, Node, PatKind,
    def::{DefKind, Res},
};
use rustc_middle::ty::{self, AdtDef, Ty, TyCtxt};
use rustc_span::{
    Span,
    def_id::{DefId, LocalDefId},
    sym,
};
use std::collections::{HashMap, HashSet};

use crate::analysis::{Analysis, Body, Call, Mode, initializers};
use crate::enums::{
    grouped, serde_spans, serialization_impls, serialization_traits,
};

fn properties(
    tcx: TyCtxt<'_>,
    id: DefId,
) -> impl Iterator<Item = (Span, String)> + '_ {
    serde_spans(tcx, id).filter_map(move |span| {
        let text = tcx.sess.source_map().span_to_snippet(span).ok()?;
        let compact = text.split_whitespace().collect::<String>();
        let args = compact.strip_prefix("#[serde(")?.strip_suffix(")]")?;
        Some((span, args.trim_end_matches(',').to_owned()))
    })
}

fn is_vec(tcx: TyCtxt<'_>, value: Ty<'_>) -> bool {
    matches!(value.kind(), ty::Adt(adt, _) if tcx.is_diagnostic_item(sym::Vec, adt.did()))
}

fn wire_name(tcx: TyCtxt<'_>, ty: Ty<'_>) -> String {
    if is_vec(tcx, ty)
        && let ty::Adt(_, args) = ty.kind()
    {
        format!("Vec<{}>", wire_name(tcx, args.type_at(0)))
    } else {
        ty.to_string().replace(' ', "")
    }
}

fn conversion_methods(tcx: TyCtxt<'_>) -> HashMap<DefId, Vec<LocalDefId>> {
    let mut methods = HashMap::<_, Vec<_>>::new();
    for id in tcx.hir_body_owners() {
        if tcx.def_kind(id) == DefKind::AssocFn
            && let Some(implementation) = tcx.impl_of_assoc(id.to_def_id())
            && let Some(template) = tcx.impl_opt_trait_ref(implementation)
            && let reference = template.instantiate_identity().skip_norm_wip()
            && !reference.def_id.is_local()
            && tcx.crate_name(reference.def_id.krate).as_str() == "core"
            && tcx.item_name(reference.def_id).as_str() == "TryFrom"
            && let ty::Adt(adt, _) = reference.self_ty().kind()
        {
            methods.entry(adt.did()).or_default().push(id);
        }
    }
    methods
}

fn construct(tcx: TyCtxt<'_>, method: LocalDefId) -> Option<LocalDefId> {
    let body = tcx.hir_body_owned_by(method);
    let checked = tcx.typeck_body(body.id());
    let mut call = Call::resolved(checked, grouped(body.value))?;
    if call.inherent(tcx, sym::Result, rustc_span::Symbol::intern("map_err")) {
        call = Call::resolved(checked, call.first()?)?;
    }
    let [input] = body.params else { return None };
    let PatKind::Binding(_, binding, _, None) = input.pat.kind else {
        return None;
    };
    for arg in call.args {
        let ExprKind::Field(row, _) = arg.kind else {
            return None;
        };
        let ExprKind::Path(ref path) = row.kind else {
            return None;
        };
        if checked.qpath_res(path, row.hir_id) != Res::Local(binding) {
            return None;
        }
    }
    if call.args.is_empty() || tcx.def_kind(call.def) != DefKind::AssocFn {
        return None;
    }
    call.def.as_local()
}

fn rebuilt(
    tcx: TyCtxt<'_>,
    method: LocalDefId,
    field: rustc_span::Symbol,
) -> Option<()> {
    let owner = construct(tcx, method)?;
    let body = tcx.hir_body_owned_by(owner);
    let checked = tcx.typeck_body(body.id());
    let ExprKind::Block(block, _) = body.value.kind else {
        return None;
    };
    if !block
        .stmts
        .iter()
        .all(|s| matches!(s.kind, rustc_hir::StmtKind::Let(_)))
    {
        return None;
    }
    let value = crate::serialized::success(tcx, checked, block.expr?);
    let ExprKind::Struct(_, fields, _) = value.kind else {
        return None;
    };
    let binding = fields.iter().find(|f| f.ident.name == field)?.expr;
    let ExprKind::Path(ref path) = binding.kind else {
        return None;
    };
    let Res::Local(id) = checked.qpath_res(path, binding.hir_id) else {
        return None;
    };
    let bindings = initializers(body);
    let ExprKind::Match(branch, _, MatchSource::TryDesugar(_)) =
        bindings.get(&id)?.kind
    else {
        return None;
    };
    let ExprKind::Call(_, [operand]) = branch.kind else {
        return None;
    };
    let mut call = Call::resolved(checked, operand)?;
    if call.inherent(tcx, sym::Result, rustc_span::Symbol::intern("map_err")) {
        call = Call::resolved(checked, call.first()?)?;
    }
    let input = call.first()?.peel_borrows();
    let ExprKind::Path(ref source_path) = input.kind else {
        return None;
    };
    let Res::Local(source) = checked.qpath_res(source_path, input.hir_id)
    else {
        return None;
    };
    if body.params.iter().any(|param| matches!(param.pat.kind,PatKind::Binding(_,binding_id,_,None) if binding_id == source)) {Some(())} else {None}
}

pub(crate) fn forwards_vector(body: &mut Body<'_, '_>, owner: LocalDefId) {
    let tcx = body.analysis.tcx;
    let item = tcx.hir_body_owned_by(owner);
    let [input] = item.params else { return };
    let PatKind::Binding(_, binding, _, None) = input.pat.kind else {
        return;
    };
    let ExprKind::Field(row, field) = grouped(item.value).kind else {
        return;
    };
    let ExprKind::Path(ref path) = row.kind else {
        return;
    };
    if field.name.as_str() != "0"
        || body.checked.qpath_res(path, row.hir_id) != Res::Local(binding)
    {
        return;
    }
    let ty::Adt(adt, _) = body.ty(row).kind() else {
        return;
    };
    if !adt.is_struct()
        || !adt.did().is_local()
        || !derived(tcx, *adt, &serialization_traits(tcx))
    {
        return;
    }
    let output = body.ty(grouped(item.value));
    if !is_vec(tcx, output)
        || output
            != tcx
                .fn_sig(owner)
                .instantiate_identity()
                .skip_binder()
                .output()
    {
        return;
    }
    let [stored] = adt.non_enum_variant().fields.raw.as_slice() else {
        return;
    };
    let Some(field_id) = stored.did.as_local() else {
        return;
    };
    let Node::Field(declaration) = tcx.hir_node_by_def_id(field_id) else {
        return;
    };
    let Ok(spelling) =
        tcx.sess.source_map().span_to_snippet(declaration.ty.span)
    else {
        return;
    };
    let target = format!(
        "into=\"{}\"",
        spelling.split_whitespace().collect::<String>()
    );
    let resolved = format!("into=\"{}\"", wire_name(tcx, output));
    for (span, attr) in properties(tcx, adt.did()) {
        if attr.split(',').any(|key| key == target || key == resolved) {
            body.record(span,"cloned-wire-vector","The serializer clones this vector just to return its only field. Derive serialization on the newtype and keep its checked decoder".into());
        }
    }
}

fn vector_api<'tcx>(body: &mut Body<'_, 'tcx>, adt: AdtDef<'tcx>) {
    let tcx = body.analysis.tcx;
    let id = adt.did();
    let [field] = adt.non_enum_variant().fields.raw.as_slice() else {
        return;
    };
    if !is_vec(
        tcx,
        tcx.type_of(field.did)
            .instantiate_identity()
            .skip_norm_wip(),
    ) {
        return;
    }
    if tcx.visibility(field.did).is_public() {
        body.record(tcx.def_span(field.did),"checked-vector-escape","A public vector can bypass its length check. Expose a slice instead".into());
    }
    let methods = tcx.inherent_impls(id).iter().flat_map(|&implementation| {
        tcx.associated_item_def_ids(implementation)
    });
    for &item in methods {
        if tcx.def_kind(item) != DefKind::AssocFn
            || !tcx.visibility(item).is_public()
        {
            continue;
        }
        let sig = tcx.fn_sig(item).instantiate_identity().skip_binder();
        if let Some(receiver) = sig.inputs().first()
            && matches!(receiver.peel_refs().kind(),ty::Adt(a,_) if a.did()==id)
            && let ty::Ref(_, inner, rustc_hir::Mutability::Mut) =
                sig.output().kind()
            && is_vec(tcx, *inner)
        {
            body.record(tcx.def_span(item),"checked-vector-escape","A mutable vector can bypass its length check. Return a mutable slice".into());
        }
    }
    if let Some(span) = mutable_target(tcx, id) {
        body.record(span,"checked-vector-escape","DerefMut exposes the checked vector for resizing. Expose a mutable slice".into());
    }
}

fn mutable_target(tcx: TyCtxt<'_>, id: DefId) -> Option<Span> {
    let wrapper = tcx.type_of(id).instantiate_identity().skip_norm_wip();
    let local = |imp: DefId| {
        imp.is_local()
            && tcx.type_of(imp).instantiate_identity().skip_norm_wip()
                == wrapper
    };
    let mut mutation = None;
    tcx.for_each_relevant_impl(
        tcx.lang_items().deref_mut_trait()?,
        wrapper,
        |imp| {
            if local(imp) {
                mutation = Some(tcx.def_span(imp));
            }
        },
    );
    let span = mutation?;
    let mut vector = None;
    tcx.for_each_relevant_impl(
        tcx.lang_items().deref_trait()?,
        wrapper,
        |imp| {
            if local(imp)
                && tcx.associated_item_def_ids(imp).iter().any(|&item| {
                    tcx.def_kind(item) == DefKind::AssocTy
                        && is_vec(
                            tcx,
                            tcx.type_of(item)
                                .instantiate_identity()
                                .skip_norm_wip(),
                        )
                })
            {
                vector = Some(span);
            }
        },
    );
    vector
}

pub(crate) fn checked_lengths<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    let tcx = body.analysis.tcx;
    if tcx.def_kind(body.owner) != DefKind::AssocFn
        || !call.inherent(tcx, sym::Vec, sym::len)
    {
        return;
    }
    let Some(raw) = call.first() else { return };
    let ExprKind::Path(ref path) = raw.kind else {
        return;
    };
    let [param] = tcx.hir_body_owned_by(body.owner).params else {
        return;
    };
    let PatKind::Binding(_, binding, _, None) = param.pat.kind else {
        return;
    };
    if body.checked.qpath_res(path, raw.hir_id) != Res::Local(binding) {
        return;
    }
    let Node::Expr(parent) = tcx.parent_hir_node(expr.hir_id) else {
        return;
    };
    if !matches!(parent.kind,ExprKind::Binary(op,..) if op.node.is_comparison())
    {
        return;
    }
    let output = tcx
        .fn_sig(body.owner)
        .instantiate_identity()
        .skip_binder()
        .output();
    let ty::Adt(result, args) = output.kind() else {
        return;
    };
    if !tcx.is_diagnostic_item(sym::Result, result.did())
        && !tcx.is_diagnostic_item(sym::Option, result.did())
    {
        return;
    }
    let ty::Adt(adt, _) = args.type_at(0).kind() else {
        return;
    };
    if adt.did().is_local()
        && adt.is_struct()
        && let Some(implementation) = tcx.impl_of_assoc(body.owner.to_def_id())
        && matches!(tcx.type_of(implementation).instantiate_identity().skip_norm_wip().kind(),ty::Adt(a,_) if a.did()==adt.did())
    {
        vector_api(body, *adt);
    }
}

pub(crate) fn declarations(analysis: &mut Analysis<'_>) {
    let tcx = analysis.tcx;
    let methods = conversion_methods(tcx);
    let traits = serialization_traits(tcx);
    let mutates = |method: DefId| {
        if tcx.def_kind(method) != DefKind::AssocFn
            || !tcx.associated_item(method).is_method()
        {
            return false;
        }
        let sig = tcx.fn_sig(method).instantiate_identity().skip_binder();
        matches!(sig.inputs().first(), Some(input) if matches!(input.kind(), ty::Ref(_, _, rustc_hir::Mutability::Mut)))
    };
    let mut cloned = HashSet::new();
    for id in tcx.iter_local_def_id() {
        if analysis.mode == Mode::Inventory
            && matches!(tcx.def_kind(id), DefKind::Impl { of_trait: true })
            && tcx.is_automatically_derived(id.to_def_id())
            && let Some(bound) = tcx.impl_opt_trait_ref(id)
            && let reference = bound.instantiate_identity().skip_norm_wip()
            && tcx.is_diagnostic_item(sym::Clone, reference.def_id)
            && let ty::Adt(adt, _) = reference.self_ty().kind()
        {
            let _ = cloned.insert(adt.did());
        }
    }
    for id in tcx.iter_local_def_id() {
        if !matches!(tcx.def_kind(id), DefKind::Struct | DefKind::Enum)
            || tcx.def_span(id).from_expansion()
        {
            continue;
        }
        let def = id.to_def_id();
        let adt = tcx.adt_def(id);
        let ty = tcx.type_of(id).instantiate_identity().skip_norm_wip();
        if cloned.contains(&def)
            && !tcx.type_is_copy_modulo_regions(
                ty::TypingEnv::non_body_analysis(tcx, id),
                ty,
            )
            && tcx
                .inherent_impls(def)
                .iter()
                .flat_map(|&imp| tcx.associated_item_def_ids(imp))
                .copied()
                .any(mutates)
        {
            analysis.record((id, tcx.def_span(id)), "model-state-clone", "This type derives Clone and has a mutable receiver. Check whether both copies can advance independently".into());
        }
        if !adt.is_struct() {
            continue;
        }
        let key = |field: &ty::FieldDef| field.name.as_str().replace('_', "");
        let name = tcx.item_name(def);
        if let [first, second] = adt.non_enum_variant().fields.raw.as_slice()
            && let Some((a, b)) = name.as_str().split_once("And")
            && ((a.eq_ignore_ascii_case(&key(first))
                && b.eq_ignore_ascii_case(&key(second)))
                || (a.eq_ignore_ascii_case(&key(second))
                    && b.eq_ignore_ascii_case(&key(first))))
        {
            analysis.record(
                (id, tcx.item_ident(id).span),
                "product-name",
                name.to_string(),
            );
        }
        let Some(conversions) = methods.get(&def) else {
            continue;
        };
        if !serialization_impls(tcx, adt, &traits)
            .contains("derive(serde::Deserialize)")
        {
            continue;
        }
        decoder(analysis, id, conversions);
    }
    for id in tcx.iter_local_def_id().filter(|&id| {
        tcx.def_kind(id) == DefKind::Field && !tcx.def_span(id).from_expansion()
    }) {
        let field = id.to_def_id();
        let field_ty =
            tcx.type_of(field).instantiate_identity().skip_norm_wip();
        let ty::Array(_, length) = field_ty.kind() else {
            continue;
        };
        if !matches!(tcx.try_normalize_erasing_regions(ty::TypingEnv::non_body_analysis(tcx, id), ty::Unnormalized::new(*length)).ok().and_then(|value| value.try_to_target_usize(tcx)), Some(n) if n > 32)
        {
            continue;
        }
        let arrays = properties(tcx, field).filter(|(_, attr)| {
            matches!(attr.strip_prefix("with=\"").and_then(|s| s.strip_suffix('"')), Some(path) if !path.contains('"') && matches!(path.rsplit("::").next(), Some("BigArray" | "serde_big_array")))
        });
        for (span, _) in arrays {
            analysis.record(
                (id, span),
                "checked-serde",
                "The array exceeds the standard Serde length limit".into(),
            );
        }
    }
}

fn decoder(
    analysis: &mut Analysis<'_>,
    id: LocalDefId,
    conversions: &[LocalDefId],
) {
    let tcx = analysis.tcx;
    let def = id.to_def_id();
    let fields = &tcx.adt_def(id).non_enum_variant().fields;
    for (span, attr) in properties(tcx, def) {
        let Some(source) = attr
            .strip_prefix("try_from=\"")
            .and_then(|s| s.strip_suffix('"'))
        else {
            continue;
        };
        if source.contains('"') {
            continue;
        }
        let Some(&method) = conversions.iter().find(|&&method|{
                let input = tcx.fn_sig(method).instantiate_identity().skip_binder().inputs()[0];
                wire_name(tcx,input) == source || matches!(input.kind(), ty::Adt(adt,args) if args.is_empty() && tcx.item_name(adt.did()).as_str() == source)
            }) else {continue};
        if fields.iter().all(|f| !tcx.visibility(f.did).is_public()) {
            analysis.record((id,span),"checked-serde", "The derived decoder uses an explicit TryFrom into private state".into());
        }
        for skip in fields
            .iter()
            .filter_map(|field| rebuilt_index(tcx, method, field))
        {
            analysis.record((id,skip), "checked-serde", "The checked decoder rebuilds this private index from its input".into());
        }
    }
}

fn rebuilt_index(
    tcx: TyCtxt<'_>,
    method: LocalDefId,
    field: &ty::FieldDef,
) -> Option<Span> {
    let value = tcx
        .type_of(field.did)
        .instantiate_identity()
        .skip_norm_wip();
    let _ = crate::keyed::map_key(tcx, value)?;
    if tcx.visibility(field.did).is_public() {
        return None;
    }
    let (site, _) =
        properties(tcx, field.did).find(|(_, text)| text == "skip")?;
    rebuilt(tcx, method, field.name)?;
    Some(site)
}

fn derived<'tcx>(
    tcx: TyCtxt<'tcx>,
    adt: AdtDef<'tcx>,
    traits: &[DefId],
) -> bool {
    serialization_impls(tcx, adt, traits).contains("derive(serde::Serialize)")
}

enum Format {
    Checkpoint,
    Identity,
}

struct Encoding<'tcx> {
    tcx: TyCtxt<'tcx>,
    seen: HashSet<Ty<'tcx>>,
    traits: Vec<DefId>,
    format: Format,
}

impl<'tcx> Encoding<'tcx> {
    fn issue(&mut self, input: Ty<'tcx>) -> Option<(&'static str, String)> {
        let ty = input.peel_refs();
        if !self.seen.insert(ty) || self.seen.len() > 2048 {
            return None;
        }
        if let ty::Slice(element) | ty::Array(element, _) = ty.kind() {
            return self.issue(*element);
        }
        if let ty::Tuple(parts) = ty.kind() {
            return parts.iter().find_map(|part| self.issue(part));
        }
        let ty::Adt(adt, args) = ty.kind() else {
            return None;
        };
        let tcx = self.tcx;
        let id = adt.did();
        if tcx.is_diagnostic_item(sym::HashMap, id)
            || tcx.is_diagnostic_item(sym::HashSet, id)
        {
            return Some((
                "canonical-unordered",
                format!(
                    "Canonical bytes depend on the iteration order of {ty}. Serialize ordered entries"
                ),
            ));
        }
        if matches!(
            tcx.crate_name(id.krate).as_str(),
            "core" | "alloc" | "std" | "enum_map"
        ) {
            return args.types().find_map(|part| self.issue(part));
        }
        if !derived(tcx, *adt, &self.traits)
            || properties(tcx, id).any(|(_, s)| s.contains("into="))
        {
            return None;
        }
        adt.variants()
            .iter()
            .enumerate()
            .find_map(|(index, variant)| self.variant(ty, index, variant))
    }

    fn variant(
        &mut self,
        owner: Ty<'tcx>,
        index: usize,
        variant: &ty::VariantDef,
    ) -> Option<(&'static str, String)> {
        let ty::Adt(adt, _) = owner.kind() else {
            return None;
        };
        if adt.is_enum() && omitted(self.tcx, variant.def_id) {
            return None;
        }
        if adt.is_enum()
            && matches!(self.format, Format::Checkpoint)
            && index > usize::from(u8::MAX)
        {
            return Some((
                "checkpoint-tag",
                format!(
                    "The tag for {owner}::{} exceeds one byte",
                    variant.name
                ),
            ));
        }
        variant
            .fields
            .iter()
            .find_map(|field| self.field(owner, field))
    }

    fn field(
        &mut self,
        owner: Ty<'tcx>,
        field: &ty::FieldDef,
    ) -> Option<(&'static str, String)> {
        let tcx = self.tcx;
        let ty::Adt(_, args) = owner.kind() else {
            return None;
        };
        if omitted(tcx, field.did) {
            return None;
        }
        if properties(tcx, field.did)
            .any(|(_, s)| s.contains("skip_serializing_if="))
        {
            return Some((
                "positional-omission",
                format!(
                    "{owner}.{} conditionally omits a positional field. Encode an Option",
                    field.name
                ),
            ));
        }
        if properties(tcx, field.did).any(|(_, s)| {
            s.contains("serialize_with=") || s.starts_with("with=")
        }) {
            return None;
        }
        self.issue(field.ty(tcx, *args).skip_norm_wip())
    }
}

fn omitted(tcx: TyCtxt<'_>, id: DefId) -> bool {
    properties(tcx, id).any(|(_, s)| {
        s.split(',')
            .any(|key| matches!(key, "skip" | "skip_serializing"))
    })
}

fn fixture_fields<'tcx>(
    body: &mut Body<'_, 'tcx>,
    record: Ty<'tcx>,
    seen: &mut HashSet<Ty<'tcx>>,
    traits: &[DefId],
) {
    if !seen.insert(record) || seen.len() > 512 {
        return;
    }
    let tcx = body.analysis.tcx;
    let ty::Adt(adt, args) = record.kind() else {
        return;
    };
    let id = adt.did();
    if matches!(
        tcx.crate_name(id.krate).as_str(),
        "core" | "alloc" | "vector_file"
    ) {
        for arg in args.types() {
            fixture_fields(body, arg, seen, traits);
        }
        return;
    }
    if !id.is_local() {
        return;
    }
    if !adt.is_struct()
        || adt.non_enum_variant().ctor.is_some()
        || !serialization_impls(tcx, *adt, traits)
            .contains("derive(serde::Deserialize)")
        || properties(tcx, id).any(|(_, attr)| {
            attr.contains("from=") || attr.contains("transparent")
        })
    {
        return;
    }
    for field in &adt.non_enum_variant().fields {
        let ty = field.ty(tcx, *args).skip_norm_wip();
        let mut attributes = properties(tcx, field.did);
        if let Some((site, attr)) = attributes.next()
            && attr == "default"
            && attributes.next().is_none()
            && matches!(ty.kind(),ty::Adt(container,_) if tcx.is_diagnostic_item(sym::Option,container.did()))
        {
            body.record(site,"redundant-option-default","A missing optional TOML field already decodes as None. Remove its plain default".into());
        }
        if properties(tcx, field.did).any(|(_, attr)| attr.contains("with=")) {
            continue;
        }
        fixture_fields(body, ty, seen, traits);
    }
}

pub(crate) fn fixture<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    let tcx = body.analysis.tcx;
    if !tcx.sess.opts.test || !crate::fixtures::decoder(tcx, call.def) {
        return;
    }
    if let ty::Adt(adt, args) = body.ty(expr).kind()
        && tcx.is_diagnostic_item(sym::Result, adt.did())
    {
        fixture_fields(
            body,
            args.type_at(0),
            &mut HashSet::new(),
            &serialization_traits(tcx),
        );
    }
}

pub(crate) fn encoder<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
    call: &Call<'tcx>,
) {
    let tcx = body.analysis.tcx;
    if body.analysis.mode != Mode::Inventory
        || tcx.crate_name(call.def.krate).as_str() != "canonical"
    {
        return;
    }
    let Some(name) = tcx.opt_item_name(call.def) else {
        return;
    };
    let format = match name.as_str() {
        "try_to_bytes" => Format::Checkpoint,
        "try_identity_bytes" => Format::Identity,
        _ => return,
    };
    let Some(value) = call.first() else { return };
    let mut encoding = Encoding {
        tcx,
        seen: HashSet::new(),
        traits: serialization_traits(tcx),
        format,
    };
    if let Some((rule, message)) = encoding.issue(body.ty(value)) {
        body.record(expr.span, rule, message);
    }
}
