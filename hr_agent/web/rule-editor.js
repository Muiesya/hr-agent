import { node } from "./client.js";
import { balancedWeights, defaultFields, defaultRubric, distributeEqualWeights, lines } from "./domain.js";

function invalidRule(field, message) {
  const details = field.closest?.("details");
  if (details) details.open = true;
  field.focus();
  throw Error(message);
}

/**
 * Instantiate a rule and scoring-dimension editor bound directly to DOM element references.
 * @param {{
 *   hardRules: HTMLElement,
 *   dimensions: HTMLElement,
 *   addHardRule: HTMLButtonElement,
 *   addDimension: HTMLButtonElement,
 *   equalizeWeights: HTMLButtonElement,
 *   weightTotal: HTMLElement,
 *   weightError: HTMLElement,
 *   preferred?: HTMLTextAreaElement|null,
 *   bonus?: HTMLTextAreaElement|null,
 *   hardRuleTemplate: HTMLTemplateElement,
 *   dimensionTemplate: HTMLTemplateElement,
 * }} elements
 * @param {{
 *   nextId?: () => number|string,
 *   onDirty?: () => void,
 *   onWeightChange?: (state: { total: number, balanced: boolean }) => void,
 * }} [options]
 */
export function createRuleEditor(elements, { nextId, onDirty, onWeightChange } = {}) {
  let localUid = 0;
  const allocateId = nextId || (() => ++localUid);

  function weightTotal() {
    return Array.from(elements.dimensions.querySelectorAll('[data-field="weight"]'))
      .reduce((sum, field) => sum + Number(field.value), 0);
  }

  function updateWeight() {
    const total = weightTotal();
    const balanced = balancedWeights(total);
    elements.weightTotal.textContent = "权重合计 " + Number(total.toFixed(2)) + "%（须达到 100%）";
    elements.weightError.hidden = balanced;
    onWeightChange?.({ total, balanced });
    return { total, balanced };
  }

  function addRow(kind, existing = null) {
    const uid = allocateId();
    const template = kind === "hard" ? elements.hardRuleTemplate : elements.dimensionTemplate;
    const row = template.content.firstElementChild.cloneNode(true);
    const control = (name) => row.querySelector('[data-field="' + name + '"]');
    for (const field of row.querySelectorAll("[data-field]")) {
      const fieldName = field.dataset.field;
      field.id = kind + "-" + fieldName + "-" + uid;
      const label = row.querySelector('[data-label-for="' + fieldName + '"]');
      if (label) label.htmlFor = field.id;
    }
    if (kind === "hard") {
      control("description").value = existing?.description || "";
      control("accept").value = existing?.accept?.join("\n") || "";
      control("reject").value = existing?.reject?.join("\n") || "";
      control("matchMode").value = existing ? (existing.matchMode || "exact") : "token";
      if (existing) {
        row.dataset.existing = "yes";
        row.dataset.fields = JSON.stringify(existing.fields || []);
        row.dataset.keyEvidence = existing.keyEvidence ? "yes" : "no";
      }
    } else {
      control("name").value = existing ? existing.name ?? "" : "项目能力";
      control("rubric").value = existing ? existing.rubric ?? "" : defaultRubric;
      const weight = existing ? existing.weight : 1;
      control("weight").value = weight == null ? "" : Number((weight * 100).toFixed(2));
    }
    row.querySelector("[data-remove]").addEventListener("click", () => {
      row.remove();
      onDirty?.();
      updateWeight();
    });
    (kind === "hard" ? elements.hardRules : elements.dimensions).append(row);
    return row;
  }

  function equalizeWeights() {
    const fields = elements.dimensions.querySelectorAll('[data-field="weight"]');
    if (!fields.length) return;
    const weights = distributeEqualWeights(fields.length);
    fields.forEach((field, index) => {
      field.value = weights[index];
    });
    onDirty?.();
    updateWeight();
  }

  function clear() {
    elements.hardRules.replaceChildren();
    elements.dimensions.replaceChildren();
    if (elements.preferred) elements.preferred.value = "";
    if (elements.bonus) elements.bonus.value = "";
  }

  function fill(details = null) {
    clear();
    const requirements = details?.requirements || [];
    const hard = requirements.filter((item) => item.kind === "required");
    for (const item of hard.length ? hard : [null]) addRow("hard", item);
    for (const item of details?.dimensions?.length ? details.dimensions : [null]) addRow("dimension", item);
    for (const [kind, field] of [["preferred", elements.preferred], ["bonus", elements.bonus]]) {
      if (!field) continue;
      field.value = requirements.filter((item) => item.kind === kind).map((item) => item.description).join("\n");
    }
    updateWeight();
  }

  function resetDefaults() {
    clear();
    addRow("hard", null);
    addRow("dimension", null);
    updateWeight();
  }

  function read(prior = null) {
    const readField = (row, key) => row.querySelector('[data-field="' + key + '"]').value.trim();
    const requirements = [];
    for (const row of elements.hardRules.children) {
      const description = readField(row, "description");
      const accept = lines(readField(row, "accept"));
      const reject = lines(readField(row, "reject"));
      if (!description && !accept.length && !reject.length) continue;
      if (!description) invalidRule(row.querySelector('[data-field="description"]'), "请填写硬性技能描述。");
      if (!accept.length && (row.dataset.existing !== "yes" || reject.length || readField(row, "matchMode") !== "exact")) {
        accept.push(description);
      }
      if (accept.length > 20 || reject.length > 20 || [...accept, ...reject].some((item) => item.length > 500)) {
        invalidRule(row.querySelector('[data-field="accept"]'), "命中关键词和排除关键词各限 20 项，每项最多 500 字。");
      }
      const fields = row.dataset.fields ? JSON.parse(row.dataset.fields) : defaultFields;
      requirements.push({
        kind: "required",
        description,
        keyEvidence: row.dataset.keyEvidence === "yes",
        accept,
        reject,
        fields: accept.length ? (fields.length ? fields : defaultFields) : [],
        matchMode: readField(row, "matchMode"),
      });
    }
    for (const [kind, field] of [["preferred", elements.preferred], ["bonus", elements.bonus]]) {
      if (!field) continue;
      for (const description of lines(field.value)) {
        const existing = prior?.requirements?.find((item) => item.kind === kind && item.description === description);
        requirements.push({ kind, description, keyEvidence: existing?.keyEvidence || false });
      }
    }
    const names = new Set();
    const rows = elements.dimensions.children;
    if (!rows.length) invalidRule(elements.addDimension, "请至少添加一项评分维度。");
    const dimensions = Array.from(rows, (row) => {
      const name = readField(row, "name");
      const rubric = readField(row, "rubric");
      const pct = Number(readField(row, "weight"));
      if (!name || !rubric) {
        invalidRule(
          row.querySelector(name ? '[data-field="rubric"]' : '[data-field="name"]'),
          "请填写维度名称和评分依据。",
        );
      }
      if (names.has(name.toLowerCase())) {
        invalidRule(row.querySelector('[data-field="name"]'), "评分维度名称不能重复。");
      }
      names.add(name.toLowerCase());
      const weight = Number((pct / 100).toFixed(6));
      if (!weight || pct <= 0 || pct > 100) {
        invalidRule(row.querySelector('[data-field="weight"]'), "维度权重须大于 0 且不超过 100%。");
      }
      return { name, weight, rubric };
    });
    if (!balancedWeights(weightTotal())) {
      invalidRule(rows[0].querySelector('[data-field="weight"]'), "评分维度权重合计须为 100%。");
    }
    return { requirements, dimensions };
  }

  elements.addHardRule.addEventListener("click", () => {
    onDirty?.();
    addRow("hard", null).querySelector("input").focus();
    updateWeight();
  });
  elements.addDimension.addEventListener("click", () => {
    onDirty?.();
    addRow("dimension", {}).querySelector("input").focus();
    updateWeight();
  });
  elements.equalizeWeights.addEventListener("click", () => equalizeWeights());
  elements.dimensions.addEventListener("input", (event) => {
    if (event.target?.matches?.('[data-field="weight"]')) updateWeight();
  });

  return {
    addRow,
    clear,
    equalizeWeights,
    fill,
    read,
    resetDefaults,
    updateWeight,
    weightTotal,
  };
}

function labeledTextarea(id, name, labelText) {
  const group = node("div", undefined, "field-group");
  const label = node("label", labelText);
  label.htmlFor = id;
  const textarea = node("textarea");
  textarea.id = id;
  textarea.name = name;
  textarea.rows = 2;
  group.append(label, textarea);
  return { group, textarea };
}

/**
 * Build a fresh mountable rule editor container without cloning another form's DOM.
 */
export function createMountedRuleEditor({ ids, hardRuleTemplate, dimensionTemplate, nextId, onDirty, onWeightChange }) {
  const root = node("div");
  if (ids.root) root.id = ids.root;

  const hardFieldset = node("fieldset");
  const hardRules = node("div", undefined, "editor-list");
  hardRules.id = ids.hardRules;
  const addHardRule = node("button", "添加硬性条件", "outline btn-sm");
  addHardRule.id = ids.addHardRule;
  addHardRule.type = "button";
  hardFieldset.append(node("legend", "硬性条件（选填）"), hardRules, addHardRule);

  const softFieldset = node("fieldset");
  const softGrid = node("div", undefined, "field-grid");
  const preferredField = labeledTextarea(ids.preferred, "preferred", "软性条件（每行一项）");
  const bonusField = labeledTextarea(ids.bonus, "bonus", "加分条件（每行一项）");
  softGrid.append(preferredField.group, bonusField.group);

  const dimensions = node("div", undefined, "editor-list");
  dimensions.id = ids.dimensions;
  const actions = node("div", undefined, "actions");
  const equalizeWeights = node("button", "平均分配权重", "outline btn-sm");
  equalizeWeights.id = ids.equalizeWeights;
  equalizeWeights.type = "button";
  const addDimension = node("button", "添加评分维度", "outline btn-sm");
  addDimension.id = ids.addDimension;
  addDimension.type = "button";
  actions.append(equalizeWeights, addDimension);

  const weightTotal = node("output", undefined, "weight-summary");
  weightTotal.id = ids.weightTotal;
  weightTotal.setAttribute("aria-live", "polite");

  const weightError = node("p", "评分维度权重合计须为 100%。", "notice");
  weightError.id = ids.weightError;
  weightError.setAttribute("role", "alert");
  weightError.setAttribute("data-error", "");
  weightError.hidden = true;

  softFieldset.append(
    node("legend", "软性条件与评分维度"),
    softGrid,
    dimensions,
    actions,
    weightTotal,
    weightError,
  );
  root.append(hardFieldset, softFieldset);

  const editor = createRuleEditor({
    hardRules,
    dimensions,
    addHardRule,
    addDimension,
    equalizeWeights,
    weightTotal,
    weightError,
    preferred: preferredField.textarea,
    bonus: bonusField.textarea,
    hardRuleTemplate,
    dimensionTemplate,
  }, { nextId, onDirty, onWeightChange });

  return {
    ...editor,
    root,
    mountBefore(anchor) {
      anchor.before(root);
    },
    unmount() {
      root.remove();
    },
  };
}
