mod producer;

use rustc_hir::{
    AmbigArg, Expr, ExprKind, GenericArg, LetStmt, PathSegment, QPath, TyKind,
    def::{DefKind, Res},
};
use rustc_middle::ty::{
    self, Ty, TyCtxt, TypeSuperVisitable, TypeVisitable, TypeVisitableExt,
    TypeVisitor, print::with_no_trimmed_paths,
};
use rustc_span::{
    SourceFileHash, SourceFileHashAlgorithm, Span, Symbol, def_id::DefId, sym,
};

use self::producer::Path;
use crate::analysis::Body;

const PROOF: &str = "collect-item-projection-proof";
type SyntaxType<'tcx> = rustc_hir::Ty<'tcx, AmbigArg>;

struct Collect<'tcx> {
    expr: &'tcx Expr<'tcx>,
    receiver: &'tcx Expr<'tcx>,
    segment: &'tcx PathSegment<'tcx>,
    def: DefId,
}

impl<'tcx> Collect<'tcx> {
    fn resolved(body: &Body<'_, 'tcx>, expr: &'tcx Expr<'tcx>) -> Option<Self> {
        let (id, segment, receiver) =
            Self::method(body, expr).or_else(|| Self::function(body, expr))?;
        let tcx = body.analysis.tcx;
        let iterator = tcx.trait_of_assoc(id)?;
        if expr.span.from_expansion()
            || !standard(tcx, iterator, sym::Iterator, sym::core)
            || tcx.item_name(id).as_str() != "collect"
        {
            return None;
        }
        Some(Self {
            expr,
            receiver,
            segment,
            def: id,
        })
    }

    fn method(
        body: &Body<'_, 'tcx>,
        expr: &'tcx Expr<'tcx>,
    ) -> Option<(DefId, &'tcx PathSegment<'tcx>, &'tcx Expr<'tcx>)> {
        let ExprKind::MethodCall(segment, receiver, [], _) = expr.kind else {
            return None;
        };
        if segment.ident.as_str() != "collect" {
            return None;
        }
        let id = body.checked.type_dependent_def_id(expr.hir_id)?;
        Some((id, segment, receiver))
    }

    fn function(
        body: &Body<'_, 'tcx>,
        expr: &'tcx Expr<'tcx>,
    ) -> Option<(DefId, &'tcx PathSegment<'tcx>, &'tcx Expr<'tcx>)> {
        let ExprKind::Call(callee, [receiver]) = expr.kind else {
            return None;
        };
        let ExprKind::Path(path) = callee.kind else {
            return None;
        };
        let segment = Path::of(path)?.last;
        if segment.ident.as_str() != "collect" {
            return None;
        }
        let Res::Def(DefKind::AssocFn, id) =
            body.checked.qpath_res(&path, callee.hir_id)
        else {
            return None;
        };
        Some((id, segment, receiver))
    }

    fn item(&self, body: &Body<'_, 'tcx>, sink: Sink) -> Option<Ty<'tcx>> {
        let tcx = body.analysis.tcx;
        let projection = tcx.get_diagnostic_item(sym::IteratorItem)?;
        if tcx.trait_of_assoc(projection) != tcx.trait_of_assoc(self.def) {
            return None;
        }
        let receiver = body.checked.expr_ty_adjusted_opt(self.receiver)?;
        let destination = body.checked.expr_ty_opt(self.expr)?;
        let projected = ty::Ty::new_projection(
            tcx,
            ty::IsRigid::No,
            projection,
            [receiver],
        );
        let env = ty::TypingEnv::post_typeck_through_borrowck(tcx, body.owner);
        let norm = |value: Ty<'tcx>| {
            tcx.try_normalize_erasing_regions(
                env,
                ty::Unnormalized::new_wip(value),
            )
            .ok()
            .filter(|&resolved| is_resolved(resolved))
        };
        let item = norm(projected)?;
        let result = norm(destination)?;
        if sink.matches(tcx, result, item) {
            Some(item)
        } else {
            None
        }
    }

    fn proof(
        &self,
        body: &Body<'_, 'tcx>,
        annotation: &SyntaxType<'tcx>,
    ) -> Option<Proof> {
        let written = Written::of(body.analysis.tcx, annotation)?;
        let slots = written.holes();
        if slots.iter().all(Option::is_none) {
            return None;
        }
        let item = self.item(body, written.sink)?;
        if !producer::is_anchored(body, self.receiver) {
            return None;
        }
        Some(Proof {
            slots,
            sink: written.sink,
            item: fingerprint(body.analysis.tcx, self.def, self.receiver, item),
        })
    }
}

struct Proof {
    slots: [Option<Span>; 2],
    sink: Sink,
    item: SourceFileHash,
}

impl Proof {
    fn record(&self, body: &mut Body<'_, '_>) {
        let kind = self.sink.name();
        let item = self.item;
        let holes =
            self.slots.into_iter().enumerate().filter_map(
                |(position, slot)| slot.map(|span| (span, position)),
            );
        for (span, position) in holes {
            emit(body, span, kind, (position, item));
        }
    }
}

fn emit(
    body: &mut Body<'_, '_>,
    span: Span,
    kind: &str,
    (position, item): (usize, SourceFileHash),
) {
    if let Some(source) = body.analysis.source_sha256(span) {
        body.record(span, PROOF, format!("{kind}:{position}:{source}:{item}"));
    }
}

fn is_resolved(value: Ty<'_>) -> bool {
    !value.has_infer()
        && !value.references_error()
        && !value.has_escaping_bound_vars()
}

pub(crate) fn expression<'tcx>(
    body: &mut Body<'_, 'tcx>,
    expr: &'tcx Expr<'tcx>,
) {
    if let Some(collect) = Collect::resolved(body, expr)
        && let Some([GenericArg::Type(annotation)]) = arguments(collect.segment)
        && let Some(proof) = collect.proof(body, annotation)
    {
        proof.record(body);
    }
}

pub(crate) fn binding<'tcx>(
    body: &mut Body<'_, 'tcx>,
    local: &'tcx LetStmt<'tcx>,
) {
    if !local.span.from_expansion()
        && matches!(
            local.pat.kind,
            rustc_hir::PatKind::Binding(..) | rustc_hir::PatKind::Wild
        )
        && let Some(annotation) =
            local.ty.and_then(rustc_hir::Ty::try_as_ambig_ty)
        && let Some(expr) = local.init
        && let Some(collect) = Collect::resolved(body, expr)
        && let Some(proof) = collect.proof(body, annotation)
    {
        proof.record(body);
    }
}

fn standard(tcx: TyCtxt<'_>, id: DefId, name: Symbol, krate: Symbol) -> bool {
    let lang_item = if krate == sym::core {
        tcx.lang_items().sized_trait()
    } else {
        tcx.lang_items().owned_box()
    };
    matches!(lang_item, Some(origin) if origin.krate == id.krate)
        && !id.is_local()
        && tcx.crate_name(id.krate) == krate
        && tcx.is_diagnostic_item(name, id)
}

fn container<'tcx>(
    tcx: TyCtxt<'tcx>,
    value: Ty<'tcx>,
    name: Symbol,
    krate: Symbol,
) -> Option<ty::GenericArgs<'tcx>> {
    let ty::Adt(adt, args) = value.kind() else {
        return None;
    };
    if standard(tcx, adt.did(), name, krate) {
        return Some(*args);
    }
    None
}

fn arguments<'tcx>(
    segment: &PathSegment<'tcx>,
) -> Option<&'tcx [GenericArg<'tcx>]> {
    let args = segment.args?;
    match args.constraints {
        [] => Some(args.args),
        _ => None,
    }
}

fn authored<'tcx>(
    tcx: TyCtxt<'tcx>,
    ty: &SyntaxType<'tcx>,
    name: Symbol,
    krate: Symbol,
) -> Option<&'tcx [GenericArg<'tcx>]> {
    let TyKind::Path(QPath::Resolved(None, path)) = ty.kind else {
        return None;
    };
    let Res::Def(DefKind::Struct | DefKind::Enum, id) = path.res else {
        return None;
    };
    let last = path.segments.last()?;
    if ty.span.from_expansion()
        || last.ident.name != name
        || !standard(tcx, id, name, krate)
    {
        return None;
    }
    arguments(last)
}

#[derive(Clone, Copy)]
enum Sink {
    Vector,
    Optional,
    Fallible,
}

impl Sink {
    const fn name(self) -> &'static str {
        match self {
            Self::Vector => "vec",
            Self::Optional => "option",
            Self::Fallible => "result",
        }
    }

    fn matches<'tcx>(
        self,
        tcx: TyCtxt<'tcx>,
        result: Ty<'tcx>,
        item: Ty<'tcx>,
    ) -> bool {
        match self {
            Self::Vector => {
                matches!(container(tcx, result, sym::Vec, sym::alloc), Some(vec) if vec.type_at(0) == item)
            }
            Self::Optional | Self::Fallible => {
                self.matches_wrapped(tcx, result, item)
            }
        }
    }

    fn matches_wrapped<'tcx>(
        self,
        tcx: TyCtxt<'tcx>,
        result: Ty<'tcx>,
        item: Ty<'tcx>,
    ) -> bool {
        let wrapper = match self {
            Self::Optional => sym::Option,
            Self::Fallible => sym::Result,
            Self::Vector => return false,
        };
        let Some(destination) = container(tcx, result, wrapper, sym::core)
        else {
            return false;
        };
        let Some(source) = container(tcx, item, wrapper, sym::core) else {
            return false;
        };
        let Some(vec) =
            container(tcx, destination.type_at(0), sym::Vec, sym::alloc)
        else {
            return false;
        };
        vec.type_at(0) == source.type_at(0)
            && (!matches!(self, Self::Fallible)
                || destination.type_at(1) == source.type_at(1))
    }
}

struct Written<'tcx> {
    sink: Sink,
    item: GenericArg<'tcx>,
    error: Option<GenericArg<'tcx>>,
}

impl<'tcx> Written<'tcx> {
    fn of(tcx: TyCtxt<'tcx>, ty: &SyntaxType<'tcx>) -> Option<Self> {
        if let Some([item]) = authored(tcx, ty, sym::Vec, sym::alloc) {
            return Some(Self {
                sink: Sink::Vector,
                item: *item,
                error: None,
            });
        }
        if let Some([GenericArg::Type(vec)]) =
            authored(tcx, ty, sym::Option, sym::core)
        {
            return Self::wrapped(tcx, Sink::Optional, vec, None);
        }
        let [GenericArg::Type(vec), error] =
            authored(tcx, ty, sym::Result, sym::core)?
        else {
            return None;
        };
        Self::wrapped(tcx, Sink::Fallible, vec, Some(*error))
    }

    fn wrapped(
        tcx: TyCtxt<'tcx>,
        sink: Sink,
        vec: &SyntaxType<'tcx>,
        error: Option<GenericArg<'tcx>>,
    ) -> Option<Self> {
        let [item] = authored(tcx, vec, sym::Vec, sym::alloc)? else {
            return None;
        };
        Some(Self {
            sink,
            item: *item,
            error,
        })
    }

    fn holes(&self) -> [Option<Span>; 2] {
        [Some(self.item), self.error].map(|arg| match arg {
            Some(GenericArg::Infer(found)) => Some(found.span),
            _ => None,
        })
    }
}

fn fingerprint<'tcx>(
    tcx: TyCtxt<'tcx>,
    method: DefId,
    receiver: &Expr<'_>,
    item: Ty<'tcx>,
) -> SourceFileHash {
    let origin = tcx
        .sess
        .source_map()
        .span_to_diagnostic_string(receiver.span);
    let collector = tcx.def_path_hash(method).0.to_hex();
    let displayed = with_no_trimmed_paths!(format!("{item}"));
    let mut provenance = TypeOrigins {
        tcx,
        definitions: vec![origin, collector, displayed],
    };
    item.visit_with(&mut provenance);
    SourceFileHash::new_in_memory(
        SourceFileHashAlgorithm::Sha256,
        provenance.definitions.join("\0"),
    )
}

struct TypeOrigins<'tcx> {
    tcx: TyCtxt<'tcx>,
    definitions: Vec<String>,
}

impl TypeOrigins<'_> {
    fn record(&mut self, id: DefId) {
        let tcx = self.tcx;
        let location = tcx.def_span(id);
        let identity = if id.is_local()
            && !location.from_expansion()
            && !location.is_dummy()
        {
            let path = with_no_trimmed_paths!(tcx.def_path_str(id));
            let source =
                tcx.sess.source_map().span_to_diagnostic_string(location);
            format!("{path}:{source}")
        } else {
            tcx.def_path_hash(id).0.to_hex()
        };
        self.definitions.push(identity);
    }
}

impl<'tcx> TypeVisitor<TyCtxt<'tcx>> for TypeOrigins<'tcx> {
    fn visit_ty(&mut self, value: Ty<'tcx>) {
        if let ty::Adt(adt, _) | ty::View(adt, ..) = value.kind() {
            self.record(adt.did());
        }
        if let ty::Foreign(id)
        | ty::FnDef(id, _)
        | ty::Closure(id, _)
        | ty::Coroutine(id, _)
        | ty::CoroutineClosure(id, _)
        | ty::CoroutineWitness(id, _) = *value.kind()
        {
            self.record(id);
        }
        if let ty::Alias(_, alias) = value.kind() {
            let (ty::AliasTyKind::Free { def_id }
            | ty::AliasTyKind::Inherent { def_id }
            | ty::AliasTyKind::Opaque { def_id }
            | ty::AliasTyKind::Projection { def_id }) = alias.kind;
            self.record(def_id);
        }
        if let ty::Dynamic(predicates, _) = value.kind() {
            self.traits(predicates);
        }
        value.super_visit_with(self);
    }

    fn visit_const(&mut self, constant: ty::Const<'tcx>) {
        if let ty::ConstKind::Alias(_, value) = constant.kind() {
            let (ty::AliasConstKind::Anon { def_id }
            | ty::AliasConstKind::Free { def_id }
            | ty::AliasConstKind::InherentImpl { def_id }
            | ty::AliasConstKind::InherentSelf { def_id }
            | ty::AliasConstKind::Projection { def_id }) = value.kind;
            self.record(def_id);
        }
        constant.super_visit_with(self);
    }
}

impl<'tcx> TypeOrigins<'tcx> {
    fn traits(
        &mut self,
        predicates: &ty::List<ty::PolyExistentialPredicate<'tcx>>,
    ) {
        for predicate in predicates {
            self.record(predicate.def_id());
        }
    }
}
