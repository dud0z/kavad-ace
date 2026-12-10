import { PluginContext } from "molstar/lib/mol-plugin/context";
import { DefaultPluginSpec } from "molstar/lib/mol-plugin/spec";
import { PluginBehaviors } from "molstar/lib/mol-plugin/behavior";
import { StructureFocusRepresentation } from "molstar/lib/mol-plugin/behavior/dynamic/selection/structure-focus-representation";
import { MolScriptBuilder as MS } from "molstar/lib/mol-script/language/builder";
import { StructureElement, StructureProperties, Bond, Unit } from "molstar/lib/mol-model/structure";
import { ColorTheme } from "molstar/lib/mol-theme/color";
import { lociLabel } from "molstar/lib/mol-theme/label";
import { Color } from "molstar/lib/mol-util/color";
import { ResidueNameColorTheme, ResidueNameColorThemeParams } from "molstar/lib/mol-theme/color/residue-name";
import { ParamDefinition } from "molstar/lib/mol-util/param-definition";
import type { StateObjectSelector } from "molstar/lib/mol-state";
import type { PluginStateObject } from "molstar/lib/mol-plugin-state/objects";
import { plddtBand } from "./plddt";
import { residueMatches, type ResidueId } from "./residue-selection";
import { ButtonsType } from "molstar/lib/mol-util/input/input-observer";

export interface ViewerStyle {
  mode: "cartoon" | "stick" | "sphere";
  highlightChain?: string | null;
  highlightResidueIds?: ResidueId[];
  selectedResidueId?: ResidueId | null;
  hoveredResidueId?: ResidueId | null;
  colorByPlddt?: boolean;
}

/** 기존 React 뷰어의 조작과 공개 구조 파일 입출력을 Mol*에 연결한다. */
export async function createMolstarViewer(container: HTMLDivElement, onHover: (label: string) => void,
  onResidueSelect?: (residue: ResidueId | null) => void) {
  const spec = DefaultPluginSpec();
  // 클릭 선택은 표와 공유하는 상태만 사용한다. 자동 확대·주변 원자 생성과 충돌하지 않게 한다.
  spec.behaviors = spec.behaviors.filter(({ transformer }) => transformer !== PluginBehaviors.Camera.FocusLoci
    && transformer !== PluginBehaviors.Representation.FocusLoci
    && transformer !== PluginBehaviors.Representation.SelectLoci
    && transformer !== StructureFocusRepresentation);
  const plugin = new PluginContext(spec);
  const canvas = document.createElement("canvas");
  canvas.style.cssText = "width:100%;height:100%;display:block";
  container.append(canvas);
  let style: ViewerStyle = { mode: "cartoon" };
  let revision = 0;
  let appliedLayout = "";
  let disposed = false;
  let structure: StateObjectSelector<PluginStateObject.Molecule.Structure> | undefined;
  let components: StateObjectSelector<PluginStateObject.Molecule.Structure>[] = [];
  let representations: StateObjectSelector<PluginStateObject.Molecule.Structure.Representation3D>[] = [];
  let selected: StateObjectSelector<PluginStateObject.Molecule.Structure> | undefined;
  let focus: StateObjectSelector<PluginStateObject.Molecule.Structure> | undefined;
  let updates = Promise.resolve();
  let residues: ResidueId[] = [];

  const residueId = (atom: StructureElement.Location): ResidueId => ({
    chainId: StructureProperties.chain.auth_asym_id(atom),
    labelChainId: StructureProperties.chain.label_asym_id(atom),
    residueNumber: StructureProperties.residue.auth_seq_id(atom),
    insertionCode: StructureProperties.residue.pdbx_PDB_ins_code(atom),
    modelIndex: StructureProperties.unit.model_index(atom),
  });

  const resolve = (target: ResidueId) => {
    const matches = residues.filter((actual) => residueMatches(actual, target));
    // 원본 체인 이름이 같은 복수 label 체인·모델을 임의로 연결하지 않는다.
    return matches.length === 1 ? matches[0] : null;
  };

  const colorParams = { revision: ParamDefinition.Value(0, { isHidden: true }) };
  const factory: ColorTheme.Factory<typeof colorParams, "group"> = (ctx, props) => {
    const amino = ResidueNameColorTheme(ctx, ParamDefinition.getDefaultValues(ResidueNameColorThemeParams));
    return {
      factory, props, granularity: "group", contextHash: revision,
      color: (location) => {
      const atom = StructureElement.Location.is(location) ? location
        : Bond.isLocation(location) ? StructureElement.Location.create(
          ctx.structure, location.aUnit, location.aUnit.elements[location.aIndex]) : undefined;
      if (!atom || !Unit.isAtomic(atom.unit)) return Color(0x8a949e);
      const current = residueId(atom);
      if (style.selectedResidueId && residueMatches(current, style.selectedResidueId)) return Color(0xd63d4a);
      if (style.hoveredResidueId && residueMatches(current, style.hoveredResidueId)) return Color(0xf59e0b);
      if (style.highlightResidueIds?.some((id) => residueMatches(current, id))) return Color(0x7c3aed);
      if (style.colorByPlddt) return Color.fromHexStyle(plddtBand(StructureProperties.atom.B_iso_or_equiv(atom)).color);
      if (style.highlightChain === StructureProperties.chain.auth_asym_id(atom)) return Color(0x256ef4);
      if (style.mode !== "cartoon" && !style.highlightChain) return amino.color(atom, false);
      return Color(0x8a949e);
      },
    };
  };
  const colorTheme: ColorTheme.Provider<typeof colorParams> = {
    name: "kavad-record", label: "공개 구조 표시", category: ColorTheme.Category.Misc,
    factory, getParams: () => colorParams, defaultValues: ParamDefinition.getDefaultValues(colorParams), isApplicable: () => true,
  };

  try {
    await plugin.init();
    if (!await plugin.initViewerAsync(canvas, container)) throw new Error("WebGL 3D 뷰어를 초기화할 수 없습니다.");
    plugin.canvas3d?.setProps({ renderer: { backgroundColor: Color(0xffffff) } });
    plugin.representation.structure.themes.colorThemeRegistry.add(colorTheme);
  } catch (error) {
    plugin.dispose();
    canvas.remove();
    throw error;
  }

  const hover = plugin.behaviors.interaction.hover.subscribe(({ current }) => {
    onHover(current.loci.kind === "empty-loci" ? "" : lociLabel(current.loci, { htmlStyling: false }));
  });
  const click = plugin.behaviors.interaction.click.subscribe(({ current, button }) => {
    if (disposed || button !== ButtonsType.Flag.Primary) return;
    if (current.loci.kind === "empty-loci") { onResidueSelect?.(null); return; }
    // 막대 표현의 결합 클릭도 Mol*가 가리킨 쪽 원자의 잔기로 연결한다.
    const loci = Bond.isLoci(current.loci) && current.loci.bonds.length
      ? Bond.toFirstStructureElementLoci(current.loci) : current.loci;
    if (!StructureElement.Loci.is(loci)) return;
    const atom = StructureElement.Loci.getFirstLocation(loci);
    if (atom && Unit.isAtomic(atom.unit) && StructureProperties.entity.type(atom) === "polymer") {
      onResidueSelect?.(residueId(atom));
    }
  });

  async function renderStyle(next: ViewerStyle) {
    if (disposed || !structure) return;
    style = {
      ...next,
      selectedResidueId: next.selectedResidueId ? resolve(next.selectedResidueId) : null,
      hoveredResidueId: next.hoveredResidueId ? resolve(next.hoveredResidueId) : null,
      highlightResidueIds: next.highlightResidueIds?.map(resolve).filter((id): id is ResidueId => id !== null),
    };
    revision++;
    const nextLayout = `${next.mode}|${next.highlightChain && !next.colorByPlddt ? next.highlightChain : ""}|${next.highlightChain ?? ""}`;
    // 표현 방식과 체인 분리 구성이 같으면 구조 표현을 다시 만들지 않고 색상 테마만 갱신한다.
    if (appliedLayout === nextLayout && representations.length > 0) {
      const update = plugin.state.data.build();
      for (const repr of representations) {
        update.to(repr.ref).update((prev) => ({
          ...prev,
          colorTheme: { name: colorTheme.name, params: { revision } },
        }));
      }
      await update.commit();
      return;
    }
    const remove = plugin.state.data.build();
    for (const component of components) remove.delete(component.ref);
    if (components.length) await remove.commit();
    if (disposed) return;
    components = [];
    representations = [];
    selected = undefined;
    focus = undefined;
    const type = next.mode === "stick" ? "ball-and-stick" : next.mode === "sphere" ? "spacefill" : "cartoon";
    const add = async (component: StateObjectSelector<PluginStateObject.Molecule.Structure> | undefined, alpha: number) => {
      if (!component || disposed) return;
      components.push(component);
      const repr = await plugin.builders.structure.representation.addRepresentation(component, {
        type: plugin.representation.structure.registry.get(type),
        typeParams: { alpha },
        color: colorTheme as never,
        colorParams: { revision },
      });
      if (repr) representations.push(repr);
    };
    if (next.highlightChain && !next.colorByPlddt) {
      const chain = MS.struct.atomProperty.macromolecular.auth_asym_id();
      const others = await plugin.builders.structure.tryCreateComponentFromExpression(structure,
        MS.struct.generator.atomGroups({ "chain-test": MS.core.rel.neq([chain, next.highlightChain]) }), "other-chains");
      await add(others, 0.45);
      selected = await plugin.builders.structure.tryCreateComponentFromExpression(structure,
        MS.struct.generator.atomGroups({ "chain-test": MS.core.rel.eq([chain, next.highlightChain]) }), "selected-chain");
      await add(selected, 1);
    } else {
      selected = await plugin.builders.structure.tryCreateComponentStatic(structure, "all");
      await add(selected, 1);
    }
    // 결정수·리간드를 제외한 단백질 범위로 초기 시점을 잡는다.
    focus = await plugin.builders.structure.tryCreateComponentFromExpression(structure,
      MS.struct.generator.atomGroups({
        "entity-test": MS.core.rel.eq([MS.struct.atomProperty.macromolecular.entityType(), "polymer"]),
        ...(next.highlightChain ? { "chain-test": MS.core.rel.eq([
          MS.struct.atomProperty.macromolecular.auth_asym_id(), next.highlightChain,
        ]) } : {}),
      }), "camera-target");
    if (focus) components.push(focus);
    appliedLayout = nextLayout;
  }

  return {
    async load(text: string, format: "pdb" | "cif", next: ViewerStyle) {
      appliedLayout = "";
      const data = await plugin.builders.data.rawData({ data: text, label: "공개 구조 파일" });
      const trajectory = await plugin.builders.structure.parseTrajectory(data, format === "cif" ? "mmcif" : "pdb");
      const model = await plugin.builders.structure.createModel(trajectory);
      structure = await plugin.builders.structure.createStructure(model, { name: "model", params: {} });
      if (!structure.obj?.data.elementCount) throw new Error("구조 파일에서 표시할 원자를 찾을 수 없습니다.");
      const ids = new Map<string, ResidueId>();
      StructureElement.Loci.forEachLocation(StructureElement.Loci.all(structure.obj.data), (atom) => {
        if (!Unit.isAtomic(atom.unit) || StructureProperties.entity.type(atom) !== "polymer") return;
        const id = residueId(atom);
        ids.set(JSON.stringify(id), id);
      });
      residues = [...ids.values()];
      await renderStyle(next);
      plugin.managers.camera.focusSphere((focus?.obj?.data ?? selected?.obj?.data ?? structure.obj!.data).boundary.sphere, { durationMs: 0 });
    },
    setStyle(next: ViewerStyle) {
      // 빠른 버튼 조작에도 상태 트리 변경은 순서대로 수행한다.
      updates = updates.catch(() => {}).then(() => renderStyle(next));
      return updates;
    },
    focusResidue(target?: ResidueId | null) {
      if (disposed || !structure?.obj) return false;
      const id = target === undefined ? style.selectedResidueId : target ? resolve(target) : null;
      if (!id) return false;
      const loci = StructureElement.Loci.fromExpression(structure.obj.data, MS.struct.generator.atomGroups({
        ...(id.modelIndex == null ? {} : {
          "atom-test": MS.core.rel.eq([MS.struct.atomProperty.core.modelIndex(), id.modelIndex]),
        }),
        "chain-test": MS.core.logic.and([
          MS.core.rel.eq([MS.struct.atomProperty.macromolecular.auth_asym_id(), id.chainId]),
          ...(id.labelChainId == null ? [] : [MS.core.rel.eq([MS.struct.atomProperty.macromolecular.label_asym_id(), id.labelChainId])]),
        ]),
        "residue-test": MS.core.logic.and([
          MS.core.rel.eq([MS.struct.atomProperty.macromolecular.auth_seq_id(), id.residueNumber]),
          MS.core.rel.eq([MS.struct.atomProperty.macromolecular.pdbx_PDB_ins_code(), id.insertionCode]),
        ]),
      }));
      if (StructureElement.Loci.isEmpty(loci)) return false;
      plugin.managers.camera.focusLoci(loci, { durationMs: 150 });
      return true;
    },
    resize() { if (!disposed) plugin.canvas3d?.handleResize(); },
    reset() {
      if (!disposed && structure) plugin.managers.camera.focusSphere(
        (focus?.obj?.data ?? selected?.obj?.data ?? structure.obj!.data).boundary.sphere, { durationMs: 0 });
    },
    dispose() {
      disposed = true;
      hover.unsubscribe();
      click.unsubscribe();
      plugin.dispose();
      canvas.remove();
    },
  };
}

export type MolstarViewer = Awaited<ReturnType<typeof createMolstarViewer>>;
