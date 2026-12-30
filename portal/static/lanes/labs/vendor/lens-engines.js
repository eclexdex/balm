/* BALM Lens | selected upstream ESM exports only, repackaged and tree-shaken. See THIRD-PARTY.txt. */

// deps/core/pkg/dist/esm/index.mjs
var Ea = Object.defineProperty;
var Ra = (t, e, n) => e in t ? Ea(t, e, { enumerable: true, configurable: true, writable: true, value: n }) : t[e] = n;
var c = (t, e, n) => Ra(t, typeof e != "symbol" ? e + "" : e, n);
var oe = class {
  constructor(e = 10) {
    c(this, "max");
    c(this, "cache");
    this.max = e, this.cache = /* @__PURE__ */ new Map();
  }
  clear() {
    this.cache.clear();
  }
  get(e) {
    let n = this.cache.get(e);
    return n && (this.cache.delete(e), this.cache.set(e, n)), n;
  }
  set(e, n) {
    this.cache.has(e) ? this.cache.delete(e) : this.cache.size >= this.max && this.cache.delete(this.first()), this.cache.set(e, n);
  }
  delete(e) {
    this.cache.delete(e);
  }
  keys() {
    return this.cache.keys();
  }
  first() {
    return this.cache.keys().next().value;
  }
};
var $t = class {
  constructor(e, n) {
    c(this, "operator");
    c(this, "child");
    this.operator = e, this.child = n;
  }
  toString() {
    return `${this.operator}(${this.child.toString()})`;
  }
};
var w = class {
  constructor(e, n, r) {
    c(this, "operator");
    c(this, "left");
    c(this, "right");
    this.operator = e, this.left = n, this.right = r;
  }
  toString() {
    return `(${this.left.toString()} ${this.operator} ${this.right.toString()})`;
  }
};
var jt = class {
  constructor() {
    c(this, "prefixParselets", {});
    c(this, "infixParselets", {});
  }
  registerInfix(e, n) {
    return this.infixParselets[e] = n, this;
  }
  registerPrefix(e, n) {
    return this.prefixParselets[e] = n, this;
  }
  prefix(e, n, r) {
    return this.registerPrefix(e, { parse(i, o) {
      let s = i.consumeAndParse(n);
      return r(o, s);
    } });
  }
  infixLeft(e, n, r) {
    return this.registerInfix(e, { parse(i, o, s) {
      let a = i.consumeAndParse(n);
      return r(o, s, a);
    }, precedence: n });
  }
  construct(e) {
    return new Zn(e, this.prefixParselets, this.infixParselets);
  }
};
var Zn = class {
  constructor(e, n, r) {
    c(this, "tokens");
    c(this, "prefixParselets");
    c(this, "infixParselets");
    this.tokens = e, this.prefixParselets = n, this.infixParselets = r;
  }
  hasMore() {
    return this.tokens.length > 0;
  }
  match(e) {
    return this.peek()?.id !== e ? false : (this.consume(), true);
  }
  consumeAndParse(e = 1 / 0) {
    let n = this.consume(), r = this.prefixParselets[n.id];
    if (!r) throw new Error(`Parse error at "${n.value}" (line ${n.line}, column ${n.column}). No matching prefix parselet.`);
    let i = r.parse(this, n);
    for (; e > this.getPrecedence(); ) {
      let o = this.consume();
      i = this.getInfixParselet(o).parse(this, i, o);
    }
    return i;
  }
  getPrecedence() {
    let e = this.peek();
    if (!e) return 1 / 0;
    let n = this.getInfixParselet(e);
    return n ? n.precedence : 1 / 0;
  }
  consume(e, n) {
    if (!this.tokens.length) throw new Error("Cant consume unknown more tokens.");
    if (e && this.peek()?.id !== e) {
      let r = this.peek();
      throw new Error(`Expected ${e} but got "${r.id}" (${r.value}) at line ${r.line} column ${r.column}.`);
    }
    if (n && this.peek()?.value !== n) {
      let r = this.peek();
      throw new Error(`Expected "${n}" but got "${r.value}" at line ${r.line} column ${r.column}.`);
    }
    return this.tokens.shift();
  }
  peek() {
    return this.tokens.length > 0 ? this.tokens[0] : void 0;
  }
  removeComments() {
    this.tokens = this.tokens.filter((e) => e.id !== "Comment");
  }
  getInfixParselet(e) {
    return this.infixParselets[e.id === "Symbol" ? e.value : e.id];
  }
};
function se(t) {
  if (t !== void 0) return Array.isArray(t) ? t : [t];
}
var Ht = "http://hl7.org";
var er = "http://terminology.hl7.org";
var Fi = `${er}/CodeSystem/v2-0203`;
function _e(t) {
  return "_" + t;
}
var cr = "unauthorized";
var Ke = { resourceType: "OperationOutcome", id: cr, issue: [{ severity: "error", code: "login", details: { text: "Unauthorized" } }] };
var Qi = { ...Ke, issue: [...Ke.issue, { severity: "error", code: "expired", details: { text: "Token expired" } }] };
var ur = { ...Ke, issue: [...Ke.issue, { severity: "error", code: "invalid", details: { text: "Token not issued for this audience" } }] };
function Aa(t, e) {
  let n = e.max && e.max === Number.MAX_SAFE_INTEGER ? Number.POSITIVE_INFINITY : e.max;
  return { path: t, description: "", type: e.type ?? [], min: e.min ?? 0, max: n ?? 1, isArray: !!n && n > 1, constraints: [] };
}
function Yi(t) {
  let e = /* @__PURE__ */ Object.create(null);
  for (let [n, r] of Object.entries(t)) e[n] = { name: n, type: n, path: n, elements: Object.fromEntries(Object.entries(r.elements).map(([i, o]) => [i, Aa(i, o)])), constraints: [], innerTypes: [] };
  return e;
}
var Xi = { Element: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] } } }, BackboneElement: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, modifierExtension: { max: 9007199254740991, type: [{ code: "Extension" }] } } }, Address: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, use: { type: [{ code: "code" }] }, type: { type: [{ code: "code" }] }, text: { type: [{ code: "string" }] }, line: { max: 9007199254740991, type: [{ code: "string" }] }, city: { type: [{ code: "string" }] }, district: { type: [{ code: "string" }] }, state: { type: [{ code: "string" }] }, postalCode: { type: [{ code: "string" }] }, country: { type: [{ code: "string" }] }, period: { type: [{ code: "Period" }] } } }, Age: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, value: { type: [{ code: "decimal" }] }, comparator: { type: [{ code: "code" }] }, unit: { type: [{ code: "string" }] }, system: { type: [{ code: "uri" }] }, code: { type: [{ code: "code" }] } } }, Annotation: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, "author[x]": { type: [{ code: "Reference", targetProfile: ["http://hl7.org/fhir/StructureDefinition/Practitioner", "http://hl7.org/fhir/StructureDefinition/Patient", "http://hl7.org/fhir/StructureDefinition/RelatedPerson", "http://hl7.org/fhir/StructureDefinition/Organization"] }, { code: "string" }] }, time: { type: [{ code: "dateTime" }] }, text: { min: 1, type: [{ code: "markdown" }] } } }, Attachment: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, contentType: { type: [{ code: "code" }] }, language: { type: [{ code: "code" }] }, data: { type: [{ code: "base64Binary" }] }, url: { type: [{ code: "url" }] }, size: { type: [{ code: "unsignedInt" }] }, hash: { type: [{ code: "base64Binary" }] }, title: { type: [{ code: "string" }] }, creation: { type: [{ code: "dateTime" }] } } }, CodeableConcept: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, coding: { max: 9007199254740991, type: [{ code: "Coding" }] }, text: { type: [{ code: "string" }] } } }, Coding: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, system: { type: [{ code: "uri" }] }, version: { type: [{ code: "string" }] }, code: { type: [{ code: "code" }] }, display: { type: [{ code: "string" }] }, userSelected: { type: [{ code: "boolean" }] } } }, ContactDetail: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, name: { type: [{ code: "string" }] }, telecom: { max: 9007199254740991, type: [{ code: "ContactPoint" }] } } }, ContactPoint: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, system: { type: [{ code: "code" }] }, value: { type: [{ code: "string" }] }, use: { type: [{ code: "code" }] }, rank: { type: [{ code: "positiveInt" }] }, period: { type: [{ code: "Period" }] } } }, Contributor: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, type: { min: 1, type: [{ code: "code" }] }, name: { min: 1, type: [{ code: "string" }] }, contact: { max: 9007199254740991, type: [{ code: "ContactDetail" }] } } }, Count: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, value: { type: [{ code: "decimal" }] }, comparator: { type: [{ code: "code" }] }, unit: { type: [{ code: "string" }] }, system: { type: [{ code: "uri" }] }, code: { type: [{ code: "code" }] } } }, DataRequirement: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, type: { min: 1, type: [{ code: "code" }] }, profile: { max: 9007199254740991, type: [{ code: "canonical", targetProfile: ["http://hl7.org/fhir/StructureDefinition/StructureDefinition"] }] }, "subject[x]": { type: [{ code: "CodeableConcept" }, { code: "Reference", targetProfile: ["http://hl7.org/fhir/StructureDefinition/Group"] }] }, mustSupport: { max: 9007199254740991, type: [{ code: "string" }] }, codeFilter: { max: 9007199254740991, type: [{ code: "DataRequirementCodeFilter" }] }, dateFilter: { max: 9007199254740991, type: [{ code: "DataRequirementDateFilter" }] }, limit: { type: [{ code: "positiveInt" }] }, sort: { max: 9007199254740991, type: [{ code: "DataRequirementSort" }] } } }, DataRequirementCodeFilter: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, path: { type: [{ code: "string" }] }, searchParam: { type: [{ code: "string" }] }, valueSet: { type: [{ code: "canonical", targetProfile: ["http://hl7.org/fhir/StructureDefinition/ValueSet"] }] }, code: { max: 9007199254740991, type: [{ code: "Coding" }] } } }, DataRequirementDateFilter: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, path: { type: [{ code: "string" }] }, searchParam: { type: [{ code: "string" }] }, "value[x]": { type: [{ code: "dateTime" }, { code: "Period" }, { code: "Duration" }] } } }, DataRequirementSort: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, path: { min: 1, type: [{ code: "string" }] }, direction: { min: 1, type: [{ code: "code" }] } } }, Distance: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, value: { type: [{ code: "decimal" }] }, comparator: { type: [{ code: "code" }] }, unit: { type: [{ code: "string" }] }, system: { type: [{ code: "uri" }] }, code: { type: [{ code: "code" }] } } }, Dosage: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, modifierExtension: { max: 9007199254740991, type: [{ code: "Extension" }] }, sequence: { type: [{ code: "integer" }] }, text: { type: [{ code: "string" }] }, additionalInstruction: { max: 9007199254740991, type: [{ code: "CodeableConcept" }] }, patientInstruction: { type: [{ code: "string" }] }, timing: { type: [{ code: "Timing" }] }, "asNeeded[x]": { type: [{ code: "boolean" }, { code: "CodeableConcept" }] }, site: { type: [{ code: "CodeableConcept" }] }, route: { type: [{ code: "CodeableConcept" }] }, method: { type: [{ code: "CodeableConcept" }] }, doseAndRate: { max: 9007199254740991, type: [{ code: "DosageDoseAndRate" }] }, maxDosePerPeriod: { type: [{ code: "Ratio" }] }, maxDosePerAdministration: { type: [{ code: "Quantity", profile: ["http://hl7.org/fhir/StructureDefinition/SimpleQuantity"] }] }, maxDosePerLifetime: { type: [{ code: "Quantity", profile: ["http://hl7.org/fhir/StructureDefinition/SimpleQuantity"] }] } } }, DosageDoseAndRate: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, type: { type: [{ code: "CodeableConcept" }] }, "dose[x]": { type: [{ code: "Range" }, { code: "Quantity", profile: ["http://hl7.org/fhir/StructureDefinition/SimpleQuantity"] }] }, "rate[x]": { type: [{ code: "Ratio" }, { code: "Range" }, { code: "Quantity", profile: ["http://hl7.org/fhir/StructureDefinition/SimpleQuantity"] }] } } }, Duration: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, value: { type: [{ code: "decimal" }] }, comparator: { type: [{ code: "code" }] }, unit: { type: [{ code: "string" }] }, system: { type: [{ code: "uri" }] }, code: { type: [{ code: "code" }] } } }, ElementDefinition: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, modifierExtension: { max: 9007199254740991, type: [{ code: "Extension" }] }, path: { min: 1, type: [{ code: "string" }] }, representation: { max: 9007199254740991, type: [{ code: "code" }] }, sliceName: { type: [{ code: "string" }] }, sliceIsConstraining: { type: [{ code: "boolean" }] }, label: { type: [{ code: "string" }] }, code: { max: 9007199254740991, type: [{ code: "Coding" }] }, slicing: { type: [{ code: "ElementDefinitionSlicing" }] }, short: { type: [{ code: "string" }] }, definition: { type: [{ code: "markdown" }] }, comment: { type: [{ code: "markdown" }] }, requirements: { type: [{ code: "markdown" }] }, alias: { max: 9007199254740991, type: [{ code: "string" }] }, min: { type: [{ code: "unsignedInt" }] }, max: { type: [{ code: "string" }] }, base: { type: [{ code: "ElementDefinitionBase" }] }, contentReference: { type: [{ code: "uri" }] }, type: { max: 9007199254740991, type: [{ code: "ElementDefinitionType" }] }, "defaultValue[x]": { type: [{ code: "base64Binary" }, { code: "boolean" }, { code: "canonical" }, { code: "code" }, { code: "date" }, { code: "dateTime" }, { code: "decimal" }, { code: "id" }, { code: "instant" }, { code: "integer" }, { code: "markdown" }, { code: "oid" }, { code: "positiveInt" }, { code: "string" }, { code: "time" }, { code: "unsignedInt" }, { code: "uri" }, { code: "url" }, { code: "uuid" }, { code: "Address" }, { code: "Age" }, { code: "Annotation" }, { code: "Attachment" }, { code: "CodeableConcept" }, { code: "Coding" }, { code: "ContactPoint" }, { code: "Count" }, { code: "Distance" }, { code: "Duration" }, { code: "HumanName" }, { code: "Identifier" }, { code: "Money" }, { code: "Period" }, { code: "Quantity" }, { code: "Range" }, { code: "Ratio" }, { code: "Reference" }, { code: "SampledData" }, { code: "Signature" }, { code: "Timing" }, { code: "ContactDetail" }, { code: "Contributor" }, { code: "DataRequirement" }, { code: "Expression" }, { code: "ParameterDefinition" }, { code: "RelatedArtifact" }, { code: "TriggerDefinition" }, { code: "UsageContext" }, { code: "Dosage" }, { code: "Meta" }] }, meaningWhenMissing: { type: [{ code: "markdown" }] }, orderMeaning: { type: [{ code: "string" }] }, "fixed[x]": { type: [{ code: "base64Binary" }, { code: "boolean" }, { code: "canonical" }, { code: "code" }, { code: "date" }, { code: "dateTime" }, { code: "decimal" }, { code: "id" }, { code: "instant" }, { code: "integer" }, { code: "markdown" }, { code: "oid" }, { code: "positiveInt" }, { code: "string" }, { code: "time" }, { code: "unsignedInt" }, { code: "uri" }, { code: "url" }, { code: "uuid" }, { code: "Address" }, { code: "Age" }, { code: "Annotation" }, { code: "Attachment" }, { code: "CodeableConcept" }, { code: "Coding" }, { code: "ContactPoint" }, { code: "Count" }, { code: "Distance" }, { code: "Duration" }, { code: "HumanName" }, { code: "Identifier" }, { code: "Money" }, { code: "Period" }, { code: "Quantity" }, { code: "Range" }, { code: "Ratio" }, { code: "Reference" }, { code: "SampledData" }, { code: "Signature" }, { code: "Timing" }, { code: "ContactDetail" }, { code: "Contributor" }, { code: "DataRequirement" }, { code: "Expression" }, { code: "ParameterDefinition" }, { code: "RelatedArtifact" }, { code: "TriggerDefinition" }, { code: "UsageContext" }, { code: "Dosage" }, { code: "Meta" }] }, "pattern[x]": { type: [{ code: "base64Binary" }, { code: "boolean" }, { code: "canonical" }, { code: "code" }, { code: "date" }, { code: "dateTime" }, { code: "decimal" }, { code: "id" }, { code: "instant" }, { code: "integer" }, { code: "markdown" }, { code: "oid" }, { code: "positiveInt" }, { code: "string" }, { code: "time" }, { code: "unsignedInt" }, { code: "uri" }, { code: "url" }, { code: "uuid" }, { code: "Address" }, { code: "Age" }, { code: "Annotation" }, { code: "Attachment" }, { code: "CodeableConcept" }, { code: "Coding" }, { code: "ContactPoint" }, { code: "Count" }, { code: "Distance" }, { code: "Duration" }, { code: "HumanName" }, { code: "Identifier" }, { code: "Money" }, { code: "Period" }, { code: "Quantity" }, { code: "Range" }, { code: "Ratio" }, { code: "Reference" }, { code: "SampledData" }, { code: "Signature" }, { code: "Timing" }, { code: "ContactDetail" }, { code: "Contributor" }, { code: "DataRequirement" }, { code: "Expression" }, { code: "ParameterDefinition" }, { code: "RelatedArtifact" }, { code: "TriggerDefinition" }, { code: "UsageContext" }, { code: "Dosage" }, { code: "Meta" }] }, example: { max: 9007199254740991, type: [{ code: "ElementDefinitionExample" }] }, "minValue[x]": { type: [{ code: "date" }, { code: "dateTime" }, { code: "instant" }, { code: "time" }, { code: "decimal" }, { code: "integer" }, { code: "positiveInt" }, { code: "unsignedInt" }, { code: "Quantity" }] }, "maxValue[x]": { type: [{ code: "date" }, { code: "dateTime" }, { code: "instant" }, { code: "time" }, { code: "decimal" }, { code: "integer" }, { code: "positiveInt" }, { code: "unsignedInt" }, { code: "Quantity" }] }, maxLength: { type: [{ code: "integer" }] }, condition: { max: 9007199254740991, type: [{ code: "id" }] }, constraint: { max: 9007199254740991, type: [{ code: "ElementDefinitionConstraint" }] }, mustSupport: { type: [{ code: "boolean" }] }, isModifier: { type: [{ code: "boolean" }] }, isModifierReason: { type: [{ code: "string" }] }, isSummary: { type: [{ code: "boolean" }] }, binding: { type: [{ code: "ElementDefinitionBinding" }] }, mapping: { max: 9007199254740991, type: [{ code: "ElementDefinitionMapping" }] } } }, ElementDefinitionSlicingDiscriminator: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, type: { min: 1, type: [{ code: "code" }] }, path: { min: 1, type: [{ code: "string" }] } } }, ElementDefinitionSlicing: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, discriminator: { max: 9007199254740991, type: [{ code: "ElementDefinitionSlicingDiscriminator" }] }, description: { type: [{ code: "string" }] }, ordered: { type: [{ code: "boolean" }] }, rules: { min: 1, type: [{ code: "code" }] } } }, ElementDefinitionBase: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, path: { min: 1, type: [{ code: "string" }] }, min: { min: 1, type: [{ code: "unsignedInt" }] }, max: { min: 1, type: [{ code: "string" }] } } }, ElementDefinitionType: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, code: { min: 1, type: [{ code: "uri" }] }, profile: { max: 9007199254740991, type: [{ code: "canonical", targetProfile: ["http://hl7.org/fhir/StructureDefinition/StructureDefinition", "http://hl7.org/fhir/StructureDefinition/ImplementationGuide"] }] }, targetProfile: { max: 9007199254740991, type: [{ code: "canonical", targetProfile: ["http://hl7.org/fhir/StructureDefinition/StructureDefinition", "http://hl7.org/fhir/StructureDefinition/ImplementationGuide"] }] }, aggregation: { max: 9007199254740991, type: [{ code: "code" }] }, versioning: { type: [{ code: "code" }] } } }, ElementDefinitionExample: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, label: { min: 1, type: [{ code: "string" }] }, "value[x]": { min: 1, type: [{ code: "base64Binary" }, { code: "boolean" }, { code: "canonical" }, { code: "code" }, { code: "date" }, { code: "dateTime" }, { code: "decimal" }, { code: "id" }, { code: "instant" }, { code: "integer" }, { code: "markdown" }, { code: "oid" }, { code: "positiveInt" }, { code: "string" }, { code: "time" }, { code: "unsignedInt" }, { code: "uri" }, { code: "url" }, { code: "uuid" }, { code: "Address" }, { code: "Age" }, { code: "Annotation" }, { code: "Attachment" }, { code: "CodeableConcept" }, { code: "Coding" }, { code: "ContactPoint" }, { code: "Count" }, { code: "Distance" }, { code: "Duration" }, { code: "HumanName" }, { code: "Identifier" }, { code: "Money" }, { code: "Period" }, { code: "Quantity" }, { code: "Range" }, { code: "Ratio" }, { code: "Reference" }, { code: "SampledData" }, { code: "Signature" }, { code: "Timing" }, { code: "ContactDetail" }, { code: "Contributor" }, { code: "DataRequirement" }, { code: "Expression" }, { code: "ParameterDefinition" }, { code: "RelatedArtifact" }, { code: "TriggerDefinition" }, { code: "UsageContext" }, { code: "Dosage" }, { code: "Meta" }] } } }, ElementDefinitionConstraint: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, key: { min: 1, type: [{ code: "id" }] }, requirements: { type: [{ code: "string" }] }, severity: { min: 1, type: [{ code: "code" }] }, human: { min: 1, type: [{ code: "string" }] }, expression: { type: [{ code: "string" }] }, xpath: { type: [{ code: "string" }] }, source: { type: [{ code: "canonical", targetProfile: ["http://hl7.org/fhir/StructureDefinition/StructureDefinition"] }] } } }, ElementDefinitionBinding: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, strength: { min: 1, type: [{ code: "code" }] }, description: { type: [{ code: "string" }] }, valueSet: { type: [{ code: "canonical", targetProfile: ["http://hl7.org/fhir/StructureDefinition/ValueSet"] }] } } }, ElementDefinitionMapping: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, identity: { min: 1, type: [{ code: "id" }] }, language: { type: [{ code: "code" }] }, map: { min: 1, type: [{ code: "string" }] }, comment: { type: [{ code: "string" }] } } }, Expression: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, description: { type: [{ code: "string" }] }, name: { type: [{ code: "id" }] }, language: { min: 1, type: [{ code: "code" }] }, expression: { type: [{ code: "string" }] }, reference: { type: [{ code: "uri" }] } } }, Extension: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, url: { min: 1, type: [{ code: "uri" }] }, "value[x]": { type: [{ code: "base64Binary" }, { code: "boolean" }, { code: "canonical" }, { code: "code" }, { code: "date" }, { code: "dateTime" }, { code: "decimal" }, { code: "id" }, { code: "instant" }, { code: "integer" }, { code: "markdown" }, { code: "oid" }, { code: "positiveInt" }, { code: "string" }, { code: "time" }, { code: "unsignedInt" }, { code: "uri" }, { code: "url" }, { code: "uuid" }, { code: "Address" }, { code: "Age" }, { code: "Annotation" }, { code: "Attachment" }, { code: "CodeableConcept" }, { code: "Coding" }, { code: "ContactPoint" }, { code: "Count" }, { code: "Distance" }, { code: "Duration" }, { code: "HumanName" }, { code: "Identifier" }, { code: "Money" }, { code: "Period" }, { code: "Quantity" }, { code: "Range" }, { code: "Ratio" }, { code: "Reference" }, { code: "SampledData" }, { code: "Signature" }, { code: "Timing" }, { code: "ContactDetail" }, { code: "Contributor" }, { code: "DataRequirement" }, { code: "Expression" }, { code: "ParameterDefinition" }, { code: "RelatedArtifact" }, { code: "TriggerDefinition" }, { code: "UsageContext" }, { code: "Dosage" }, { code: "Meta" }] } } }, HumanName: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, use: { type: [{ code: "code" }] }, text: { type: [{ code: "string" }] }, family: { type: [{ code: "string" }] }, given: { max: 9007199254740991, type: [{ code: "string" }] }, prefix: { max: 9007199254740991, type: [{ code: "string" }] }, suffix: { max: 9007199254740991, type: [{ code: "string" }] }, period: { type: [{ code: "Period" }] } } }, Identifier: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, use: { type: [{ code: "code" }] }, type: { type: [{ code: "CodeableConcept" }] }, system: { type: [{ code: "uri" }] }, value: { type: [{ code: "string" }] }, period: { type: [{ code: "Period" }] }, assigner: { type: [{ code: "Reference", targetProfile: ["http://hl7.org/fhir/StructureDefinition/Organization"] }] } } }, MarketingStatus: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, modifierExtension: { max: 9007199254740991, type: [{ code: "Extension" }] }, country: { min: 1, type: [{ code: "CodeableConcept" }] }, jurisdiction: { type: [{ code: "CodeableConcept" }] }, status: { min: 1, type: [{ code: "CodeableConcept" }] }, dateRange: { min: 1, type: [{ code: "Period" }] }, restoreDate: { type: [{ code: "dateTime" }] } } }, Meta: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, versionId: { type: [{ code: "id" }] }, lastUpdated: { type: [{ code: "instant" }] }, source: { type: [{ code: "uri" }] }, profile: { max: 9007199254740991, type: [{ code: "canonical", targetProfile: ["http://hl7.org/fhir/StructureDefinition/StructureDefinition"] }] }, security: { max: 9007199254740991, type: [{ code: "Coding" }] }, tag: { max: 9007199254740991, type: [{ code: "Coding" }] }, project: { type: [{ code: "uri" }] }, author: { type: [{ code: "Reference" }] }, onBehalfOf: { type: [{ code: "Reference" }] }, account: { type: [{ code: "Reference" }] }, accounts: { max: 9007199254740991, type: [{ code: "Reference" }] }, compartment: { max: 9007199254740991, type: [{ code: "Reference" }] }, deleted: { type: [{ code: "boolean" }] } } }, Money: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, value: { type: [{ code: "decimal" }] }, currency: { type: [{ code: "code" }] } } }, Narrative: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, status: { min: 1, type: [{ code: "code" }] }, div: { min: 1, type: [{ code: "xhtml" }] } } }, ParameterDefinition: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, name: { type: [{ code: "code" }] }, use: { min: 1, type: [{ code: "code" }] }, min: { type: [{ code: "integer" }] }, max: { type: [{ code: "string" }] }, documentation: { type: [{ code: "string" }] }, type: { min: 1, type: [{ code: "code" }] }, profile: { type: [{ code: "canonical", targetProfile: ["http://hl7.org/fhir/StructureDefinition/StructureDefinition"] }] } } }, Period: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, start: { type: [{ code: "dateTime" }] }, end: { type: [{ code: "dateTime" }] } } }, Population: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, modifierExtension: { max: 9007199254740991, type: [{ code: "Extension" }] }, "age[x]": { type: [{ code: "Range" }, { code: "CodeableConcept" }] }, gender: { type: [{ code: "CodeableConcept" }] }, race: { type: [{ code: "CodeableConcept" }] }, physiologicalCondition: { type: [{ code: "CodeableConcept" }] } } }, ProdCharacteristic: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, modifierExtension: { max: 9007199254740991, type: [{ code: "Extension" }] }, height: { type: [{ code: "Quantity" }] }, width: { type: [{ code: "Quantity" }] }, depth: { type: [{ code: "Quantity" }] }, weight: { type: [{ code: "Quantity" }] }, nominalVolume: { type: [{ code: "Quantity" }] }, externalDiameter: { type: [{ code: "Quantity" }] }, shape: { type: [{ code: "string" }] }, color: { max: 9007199254740991, type: [{ code: "string" }] }, imprint: { max: 9007199254740991, type: [{ code: "string" }] }, image: { max: 9007199254740991, type: [{ code: "Attachment" }] }, scoring: { type: [{ code: "CodeableConcept" }] } } }, ProductShelfLife: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, modifierExtension: { max: 9007199254740991, type: [{ code: "Extension" }] }, identifier: { type: [{ code: "Identifier" }] }, type: { min: 1, type: [{ code: "CodeableConcept" }] }, period: { min: 1, type: [{ code: "Quantity" }] }, specialPrecautionsForStorage: { max: 9007199254740991, type: [{ code: "CodeableConcept" }] } } }, Quantity: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, value: { type: [{ code: "decimal" }] }, comparator: { type: [{ code: "code" }] }, unit: { type: [{ code: "string" }] }, system: { type: [{ code: "uri" }] }, code: { type: [{ code: "code" }] } } }, Range: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, low: { type: [{ code: "Quantity", profile: ["http://hl7.org/fhir/StructureDefinition/SimpleQuantity"] }] }, high: { type: [{ code: "Quantity", profile: ["http://hl7.org/fhir/StructureDefinition/SimpleQuantity"] }] } } }, Ratio: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, numerator: { type: [{ code: "Quantity" }] }, denominator: { type: [{ code: "Quantity" }] } } }, Reference: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, reference: { type: [{ code: "string" }] }, type: { type: [{ code: "uri" }] }, identifier: { type: [{ code: "Identifier" }] }, display: { type: [{ code: "string" }] } } }, RelatedArtifact: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, type: { min: 1, type: [{ code: "code" }] }, label: { type: [{ code: "string" }] }, display: { type: [{ code: "string" }] }, citation: { type: [{ code: "markdown" }] }, url: { type: [{ code: "url" }] }, document: { type: [{ code: "Attachment" }] }, resource: { type: [{ code: "canonical", targetProfile: ["http://hl7.org/fhir/StructureDefinition/Resource"] }] } } }, SampledData: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, origin: { min: 1, type: [{ code: "Quantity", profile: ["http://hl7.org/fhir/StructureDefinition/SimpleQuantity"] }] }, period: { min: 1, type: [{ code: "decimal" }] }, factor: { type: [{ code: "decimal" }] }, lowerLimit: { type: [{ code: "decimal" }] }, upperLimit: { type: [{ code: "decimal" }] }, dimensions: { min: 1, type: [{ code: "positiveInt" }] }, data: { type: [{ code: "string" }] } } }, Signature: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, type: { min: 1, max: 9007199254740991, type: [{ code: "Coding" }] }, when: { min: 1, type: [{ code: "instant" }] }, who: { min: 1, type: [{ code: "Reference", targetProfile: ["http://hl7.org/fhir/StructureDefinition/Practitioner", "http://hl7.org/fhir/StructureDefinition/PractitionerRole", "http://hl7.org/fhir/StructureDefinition/RelatedPerson", "http://hl7.org/fhir/StructureDefinition/Patient", "http://hl7.org/fhir/StructureDefinition/Device", "http://hl7.org/fhir/StructureDefinition/Organization"] }] }, onBehalfOf: { type: [{ code: "Reference", targetProfile: ["http://hl7.org/fhir/StructureDefinition/Practitioner", "http://hl7.org/fhir/StructureDefinition/PractitionerRole", "http://hl7.org/fhir/StructureDefinition/RelatedPerson", "http://hl7.org/fhir/StructureDefinition/Patient", "http://hl7.org/fhir/StructureDefinition/Device", "http://hl7.org/fhir/StructureDefinition/Organization"] }] }, targetFormat: { type: [{ code: "code" }] }, sigFormat: { type: [{ code: "code" }] }, data: { type: [{ code: "base64Binary" }] } } }, SubstanceAmount: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, modifierExtension: { max: 9007199254740991, type: [{ code: "Extension" }] }, "amount[x]": { type: [{ code: "Quantity" }, { code: "Range" }, { code: "string" }] }, amountType: { type: [{ code: "CodeableConcept" }] }, amountText: { type: [{ code: "string" }] }, referenceRange: { type: [{ code: "SubstanceAmountReferenceRange" }] } } }, SubstanceAmountReferenceRange: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, lowLimit: { type: [{ code: "Quantity" }] }, highLimit: { type: [{ code: "Quantity" }] } } }, Timing: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, modifierExtension: { max: 9007199254740991, type: [{ code: "Extension" }] }, event: { max: 9007199254740991, type: [{ code: "dateTime" }] }, repeat: { type: [{ code: "TimingRepeat" }] }, code: { type: [{ code: "CodeableConcept" }] } } }, TimingRepeat: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, "bounds[x]": { type: [{ code: "Duration" }, { code: "Range" }, { code: "Period" }] }, count: { type: [{ code: "positiveInt" }] }, countMax: { type: [{ code: "positiveInt" }] }, duration: { type: [{ code: "decimal" }] }, durationMax: { type: [{ code: "decimal" }] }, durationUnit: { type: [{ code: "code" }] }, frequency: { type: [{ code: "positiveInt" }] }, frequencyMax: { type: [{ code: "positiveInt" }] }, period: { type: [{ code: "decimal" }] }, periodMax: { type: [{ code: "decimal" }] }, periodUnit: { type: [{ code: "code" }] }, dayOfWeek: { max: 9007199254740991, type: [{ code: "code" }] }, timeOfDay: { max: 9007199254740991, type: [{ code: "time" }] }, when: { max: 9007199254740991, type: [{ code: "code" }] }, offset: { type: [{ code: "unsignedInt" }] } } }, TriggerDefinition: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, type: { min: 1, type: [{ code: "code" }] }, name: { type: [{ code: "string" }] }, "timing[x]": { type: [{ code: "Timing" }, { code: "Reference", targetProfile: ["http://hl7.org/fhir/StructureDefinition/Schedule"] }, { code: "date" }, { code: "dateTime" }] }, data: { max: 9007199254740991, type: [{ code: "DataRequirement" }] }, condition: { type: [{ code: "Expression" }] } } }, UsageContext: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, code: { min: 1, type: [{ code: "Coding" }] }, "value[x]": { min: 1, type: [{ code: "CodeableConcept" }, { code: "Quantity" }, { code: "Range" }, { code: "Reference", targetProfile: ["http://hl7.org/fhir/StructureDefinition/PlanDefinition", "http://hl7.org/fhir/StructureDefinition/ResearchStudy", "http://hl7.org/fhir/StructureDefinition/InsurancePlan", "http://hl7.org/fhir/StructureDefinition/HealthcareService", "http://hl7.org/fhir/StructureDefinition/Group", "http://hl7.org/fhir/StructureDefinition/Location", "http://hl7.org/fhir/StructureDefinition/Organization"] }] } } }, MoneyQuantity: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, value: { type: [{ code: "decimal" }] }, comparator: { type: [{ code: "code" }] }, unit: { type: [{ code: "string" }] }, system: { type: [{ code: "uri" }] }, code: { type: [{ code: "code" }] } } }, SimpleQuantity: { elements: { id: { type: [{ code: "string" }] }, extension: { max: 9007199254740991, type: [{ code: "Extension" }] }, value: { type: [{ code: "decimal" }] }, comparator: { max: 0, type: [{ code: "code" }] }, unit: { type: [{ code: "string" }] }, system: { type: [{ code: "uri" }] }, code: { type: [{ code: "code" }] } } }, IdentityProvider: { elements: { issuer: { type: [{ code: "string" }] }, audience: { type: [{ code: "string" }] }, jwksUrl: { type: [{ code: "string" }] }, authorizeUrl: { type: [{ code: "string" }] }, tokenUrl: { type: [{ code: "string" }] }, tokenAuthMethod: { type: [{ code: "code" }] }, userInfoUrl: { type: [{ code: "string" }] }, userInfoMode: { type: [{ code: "code" }] }, userInfoApiKey: { type: [{ code: "string" }] }, clientId: { type: [{ code: "string" }] }, clientSecret: { type: [{ code: "string" }] }, usePkce: { type: [{ code: "boolean" }] }, useSubject: { type: [{ code: "boolean" }] }, identitySource: { type: [{ code: "code" }] }, identityMappingMode: { type: [{ code: "code" }] } } } };
var Fe = Yi(Xi);
var Zi = /* @__PURE__ */ Object.create(null);
function ro(t) {
  let e;
  return e = Zi[t], e || (e = Zi[t] = /* @__PURE__ */ Object.create(null)), e;
}
function Ue(t, e) {
  if (e) {
    let n = ro(e)[t];
    if (n) return n;
  }
  return Fe[t];
}
function Tr(t, e, n) {
  let r = t.path;
  return Na(_(t, e, n), r, e);
}
function Na(t, e, n) {
  let r = e ? e + "." : "";
  return t === void 0 ? { type: "undefined", value: void 0, path: `${r}${n}` } : Array.isArray(t) ? t.map((i, o) => ({ ...i, path: `${r}${n}[${o}]` })) : { ...t, path: `${r}${n}` };
}
var La = new oe(1e3);
var tn = { canonical: /^\S*$/, code: /^[^\s]+( [^\s]+)*$/, date: /^(\d(\d(\d[1-9]|[1-9]0)|[1-9]00)|[1-9]000)(-(0[1-9]|1[0-2])(-(0[1-9]|[1-2]\d|3[0-1]))?)?$/, dateTime: /^(\d(\d(\d[1-9]|[1-9]0)|[1-9]00)|[1-9]000)(-(0[1-9]|1[0-2])(-(0[1-9]|[1-2]\d|3[0-1])(T([01]\d|2[0-3])(:[0-5]\d:([0-5]\d|60)(\.\d{1,9})?)?)?)?(Z|[+-]((0\d|1[0-3]):[0-5]\d|14:00)?)?)?$/, id: /^[A-Za-z0-9\-.]{1,64}$/, instant: /^(\d(\d(\d[1-9]|[1-9]0)|[1-9]00)|[1-9]000)-(0[1-9]|1[0-2])-(0[1-9]|[1-2]\d|3[0-1])T([01]\d|2[0-3]):[0-5]\d:([0-5]\d|60)(\.\d{1,9})?(Z|[+-]((0\d|1[0-3]):[0-5]\d|14:00))$/, markdown: /^[\r\n\t\u0020-\uFFFF]+$/, oid: /^urn:oid:[0-2](\.(0|[1-9]\d*))+$/, string: /^[\r\n\t\u0020-\uFFFF]+$/, time: /^([01]\d|2[0-3]):[0-5]\d:([0-5]\d|60)(\.\d{1,9})?$/, uri: /^\S*$/, url: /^\S*$/, uuid: /^urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/, xhtml: /.*/ };
function x(t) {
  return [{ type: p.boolean, value: t }];
}
function C(t) {
  return t == null ? { type: "undefined", value: void 0 } : Number.isSafeInteger(t) ? { type: p.integer, value: t } : typeof t == "number" ? { type: p.decimal, value: t } : typeof t == "boolean" ? { type: p.boolean, value: t } : typeof t == "string" ? { type: p.string, value: t } : N(t) ? { type: p.Quantity, value: t } : V(t) ? { type: t.resourceType, value: t } : Or(t) ? { type: p.CodeableConcept, value: t } : an(t) ? { type: p.Coding, value: t } : { type: p.BackboneElement, value: t };
}
function Y(t) {
  return t.length === 0 ? false : !!t[0].value;
}
function L(t, e) {
  if (t.length !== 0) {
    if (t.length === 1 && (!e || t[0].type === e)) return t[0];
    {
      let n = e ? ` of type ${e}` : "";
      throw new Error(`Expected singleton${n}, but found ${JSON.stringify(t)}`);
    }
  }
}
function _(t, e, n) {
  if (!t.value) return;
  let r = cn(t.type, e, n?.profileUrl);
  return r ? Qa(t, e, r) : za(t, e);
}
function Qa(t, e, n) {
  let r = t.value, i = n.type;
  if (!i || i.length === 0) return;
  let o, s = "undefined", a, u = n.path.lastIndexOf("."), d = n.path.substring(u + 1), l = d, f = false;
  d.endsWith("[x]") && (l = d.substring(0, d.length - 3), f = true);
  for (let m of i) {
    let S = l;
    if (f && (S += F(m.code)), o = r[S], a = r[_e(S)], o !== void 0 || a !== void 0) {
      s = m.code;
      break;
    }
  }
  if (a) if (Array.isArray(o)) {
    o = o.slice();
    for (let m = 0; m < Math.max(o.length, a.length); m++) o[m] = Ir(o[m], a[m]);
  } else if (!o && Array.isArray(a)) {
    o = a.slice();
    for (let m = 0; m < a.length; m++) o[m] = Ir(void 0, a[m]);
  } else o = Ir(o, a);
  if (!A(o)) return (s === "Element" || s === "BackboneElement") && (s = n.type[0].code), Array.isArray(o) ? o.map((m) => po(m, s)) : po(o, s);
}
function po(t, e) {
  return e === "Resource" && V(t) && (e = t.resourceType), { type: e, value: t };
}
function za(t, e) {
  let n = t.value;
  if (!n || typeof n != "object") return;
  let r;
  if (e in n) {
    let i = n[e];
    Array.isArray(i) ? r = i.map(C) : r = C(i);
  } else {
    let i = e.endsWith("[x]") ? e.substring(0, e.length - 3) : e;
    for (let o of Object.values(p)) {
      let s = i + F(o);
      if (s in n) {
        let a = n[s];
        Array.isArray(a) ? r = a.map((u) => ({ type: o, value: u })) : r = { type: o, value: a };
        break;
      }
    }
  }
  if (Array.isArray(r)) {
    if (r.length === 0 || A(r[0])) return;
  } else if (A(r)) return;
  return r;
}
function on(t) {
  let e = [], n = /* @__PURE__ */ new Set(), r = [];
  for (let i of t) {
    let o = i.value?.valueOf();
    if (typeof o == "string" || typeof o == "boolean") {
      if (n.has(o)) continue;
      n.add(o);
    } else {
      if (r.some((s) => Y(Tt(i, s)))) continue;
      r.push(i);
    }
    e.push(i);
  }
  return e;
}
function ho(t) {
  return x(!Y(t));
}
function go(t, e) {
  return t.length === 0 || e.length === 0 ? [] : t.length !== e.length ? x(false) : x(t.every((n, r) => Y(Tt(n, e[r]))));
}
function yo(t, e) {
  return t.length === 0 || e.length === 0 ? [] : t.length !== e.length ? x(true) : x(t.some((n, r) => !Y(Tt(n, e[r]))));
}
function Tt(t, e) {
  let n = t.value?.valueOf(), r = e.value?.valueOf();
  return typeof n == "number" && typeof r == "number" ? x(Math.abs(n - r) < 1e-8) : N(n) && N(r) ? x(So(n, r)) : x(typeof n == "object" && typeof r == "object" ? Ar(t, e) : n === r);
}
function wr(t, e) {
  return t.length === 0 && e.length === 0 ? x(true) : t.length !== e.length ? x(false) : (t.sort(fo), e.sort(fo), x(t.every((n, r) => Y(Ja(n, e[r])))));
}
function Ja(t, e) {
  let { type: n, value: r } = t, { type: i, value: o } = e, s = r?.valueOf(), a = o?.valueOf();
  return typeof s == "number" && typeof a == "number" ? x(Math.abs(s - a) < 0.01) : N(s) && N(a) ? x(So(s, a)) : x(n === "Coding" && i === "Coding" ? typeof s != "object" || typeof a != "object" ? false : s.code === a.code && s.system === a.system : typeof s == "object" && typeof a == "object" ? Ar({ ...s, id: void 0 }, { ...a, id: void 0 }) : typeof s == "string" && typeof a == "string" ? s.toLowerCase() === a.toLowerCase() : s === a);
}
function fo(t, e) {
  let n = t.value?.valueOf(), r = e.value?.valueOf();
  return typeof n == "number" && typeof r == "number" ? n - r : typeof n == "string" && typeof r == "string" ? n.localeCompare(r) : 0;
}
function nt(t, e) {
  let { value: n } = t;
  if (n == null) return false;
  let r = e;
  switch (r.startsWith("System.") && (r = r.substring(7)), r.startsWith("FHIR.") && (r = r.substring(5)), r) {
    case "Boolean":
      return typeof n == "boolean";
    case "Decimal":
    case "Integer":
      return typeof n == "number";
    case "Date":
      return xo(n);
    case "DateTime":
      return rn(n);
    case "Time":
      return typeof n == "string" && !!/^T\d/.exec(n);
    case "Period":
      return vo(n);
    case "Quantity":
      return N(n);
    default:
      return t.type === r || typeof n == "object" && n?.resourceType === r;
  }
}
function xo(t) {
  return typeof t == "string" && !!tn.date.exec(t);
}
function rn(t) {
  return typeof t == "string" && !!tn.dateTime.exec(t);
}
function vo(t) {
  return !!(t && typeof t == "object" && ("start" in t && rn(t.start) || "end" in t && rn(t.end)));
}
function N(t) {
  return !!(t && typeof t == "object" && "value" in t && typeof t.value == "number");
}
function So(t, e) {
  return Math.abs(t.value - e.value) < 0.01 && (t.unit === e.unit || t.code === e.code || t.unit === e.code || t.code === e.unit);
}
function Ar(t, e) {
  let n = Object.keys(t), r = Object.keys(e);
  if (n.length !== r.length) return false;
  for (let i of n) {
    let o = t[i], s = e[i];
    if (mo(o) && mo(s)) {
      if (!Ar(o, s)) return false;
    } else if (o !== s) return false;
  }
  return true;
}
function mo(t) {
  return t !== null && typeof t == "object";
}
function Ir(t, e) {
  if (e) {
    if (typeof e != "object") throw new Error("Primitive extension must be an object");
    return Ka(t ?? {}, e);
  }
  return t;
}
function Ka(t, e) {
  return delete e.__proto__, delete e.constructor, Object.assign(t, e);
}
function ie(t) {
  if (t) return j(t) ? t.reference.split("/")[1] : t.id;
}
function un(t, e) {
  let n = new Date(t);
  n.setUTCHours(0, 0, 0, 0);
  let r = e ? new Date(e) : /* @__PURE__ */ new Date();
  r.setUTCHours(0, 0, 0, 0);
  let i = n.getUTCFullYear(), o = n.getUTCMonth(), s = n.getUTCDate(), a = r.getUTCFullYear(), u = r.getUTCMonth(), d = r.getUTCDate(), l = a - i;
  (u < o || u === o && d < s) && l--;
  let f = a * 12 + u - (i * 12 + o);
  d < s && f--;
  let m = Math.floor((r.getTime() - n.getTime()) / (1e3 * 60 * 60 * 24));
  return { years: l, months: f, days: m };
}
function Et(t, e) {
  let [n, ...r] = se(e);
  if (!n) return [];
  let i = t?.extension?.filter((o) => o.url === n) ?? [];
  return r.length > 0 ? i.flatMap((o) => Et(o, r)) : i;
}
function A(t) {
  if (t == null) return true;
  let e = typeof t;
  return e === "string" || e === "object" ? !ge(t) : false;
}
function ge(t) {
  if (t == null) return false;
  let e = typeof t;
  return e === "string" && t !== "" || e === "object" && ("length" in t && t.length > 0 || Object.keys(t).length > 0);
}
function I(t) {
  return t !== null && typeof t == "object";
}
function an(t) {
  return I(t) && "code" in t && typeof t.code == "string";
}
function Or(t) {
  return I(t) && "coding" in t && Array.isArray(t.coding) && t.coding.every(an);
}
var Ro = [];
for (let t = 0; t < 256; t++) Ro.push(t.toString(16).padStart(2, "0"));
function F(t) {
  return t ? t.charAt(0).toUpperCase() + t.substring(1) : "";
}
function kr(t, e) {
  return t.coding?.find((n) => n.system === e)?.code;
}
var v = Object.freeze([]);
var p = { Address: "Address", Age: "Age", Annotation: "Annotation", Attachment: "Attachment", BackboneElement: "BackboneElement", CodeableConcept: "CodeableConcept", Coding: "Coding", ContactDetail: "ContactDetail", ContactPoint: "ContactPoint", Contributor: "Contributor", Count: "Count", DataRequirement: "DataRequirement", Distance: "Distance", Dosage: "Dosage", Duration: "Duration", Element: "Element", ElementDefinition: "ElementDefinition", Expression: "Expression", Extension: "Extension", HumanName: "HumanName", Identifier: "Identifier", MarketingStatus: "MarketingStatus", Meta: "Meta", Money: "Money", MoneyQuantity: "MoneyQuantity", Narrative: "Narrative", ParameterDefinition: "ParameterDefinition", Period: "Period", Population: "Population", ProdCharacteristic: "ProdCharacteristic", ProductShelfLife: "ProductShelfLife", Quantity: "Quantity", Range: "Range", Ratio: "Ratio", Reference: "Reference", RelatedArtifact: "RelatedArtifact", SampledData: "SampledData", Signature: "Signature", SimpleQuantity: "SimpleQuantity", SubstanceAmount: "SubstanceAmount", SystemString: "http://hl7.org/fhirpath/System.String", Timing: "Timing", TriggerDefinition: "TriggerDefinition", UsageContext: "UsageContext", base64Binary: "base64Binary", boolean: "boolean", canonical: "canonical", code: "code", date: "date", dateTime: "dateTime", decimal: "decimal", id: "id", instant: "instant", integer: "integer", markdown: "markdown", oid: "oid", positiveInt: "positiveInt", string: "string", time: "time", unsignedInt: "unsignedInt", uri: "uri", url: "url", uuid: "uuid", xhtml: "xhtml" };
function cn(t, e, n) {
  let r = Ue(t, n);
  if (r) return Wo(r.elements, e);
}
function Wo(t, e) {
  let n = t[e] ?? t[e + "[x]"];
  if (n) return n;
  for (let r = 0; r < e.length; r++) {
    let i = e[r];
    if (i >= "A" && i <= "Z") {
      let o = e.slice(0, r) + "[x]", s = t[o];
      if (s) return s;
    }
  }
}
function V(t, e) {
  return !(!t || typeof t != "object" || !("resourceType" in t) || e && t.resourceType !== e);
}
function j(t, e) {
  return t && typeof t == "object" && "reference" in t && typeof t.reference == "string" ? e ? t.reference.match(new RegExp(`^${e}(/|\\?)`)) !== null : true : false;
}
var Wr = /^[?,*\d/-]+$/;
var Br = { min: 0, max: 59, chars: [], validChars: Wr };
var jo = Br;
var Ho = { min: 0, max: 23, chars: [], validChars: Wr };
var Go = { min: 1, max: 31, chars: ["L"], validChars: /^[?,*\dL/-]+$/ };
var Qo = { min: 1, max: 12, chars: [], validChars: Wr, aliases: true };
var zo = { min: 0, max: 7, chars: ["L"], validChars: /^[?,*\dL#/-]+$/, aliases: true, dayOfWeek: true };
var Jo = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
var Lc = { jan: 1, feb: 2, mar: 3, apr: 4, may: 5, jun: 6, jul: 7, aug: 8, sep: 9, oct: 10, nov: 11, dec: 12, sun: 0, mon: 1, tue: 2, wed: 3, thu: 4, fri: 5, sat: 6 };
var Fc = { "@yearly": "0 0 0 1 1 *", "@annually": "0 0 0 1 1 *", "@monthly": "0 0 0 1 * *", "@weekly": "0 0 0 * * 0", "@daily": "0 0 0 * * *", "@hourly": "0 0 * * * *", "@minutely": "0 * * * * *", "@secondly": "* * * * * *", "@weekdays": "0 0 0 * * 1-5", "@weekends": "0 0 0 * * 0,6" };
var Uc = 256;
var Bc = 1024;
function Yo(t) {
  if (!t || t === "@secondly" || t.trim().split(/\s+/).length > 5) return false;
  try {
    return Wc(t), true;
  } catch {
    return false;
  }
}
function Wc(t) {
  let e = Fc[t] ?? t;
  if (e.length > Bc) throw new Error("Expression too long");
  let n = e.trim().split(/\s+/), [r, i, o, s, a, u] = [...["0", "*", "*", "*", "*", "*"].slice(0, 6 - n.length), ...n], d = ot(r, Br), l = ot(i, jo), f = ot(o, Ho), m = ot(a, Qo), S = ot(s, Go), E = ot(jc(u), zo);
  if (m.length === 1) {
    let W = S.filter((q) => typeof q != "number" || q <= Jo[+m[0] - 1]);
    S = W.length > 0 ? W : S;
  }
  for (let [W, q] of [[d, Br], [l, jo], [f, Ho], [S, Go], [m, Qo], [E, zo]]) Hc(W, q);
  if (E.includes("L")) throw new Error("Standalone L in day of week");
  if (!(s.includes("L") || S.includes("L")) && (u === "*" || u === "?")) {
    let W = Math.max(...m.map((q) => Jo[+q - 1]));
    if (Math.min(...S.map(Number)) > W) throw new Error("Day of month never occurs");
  }
  if (m.length === 1 && m[0] === 2 && Number(u.split("#")[1]) === 5) throw new Error("No reliable 5th weekday in February");
}
function ot(t, e) {
  let n = t;
  if (e.aliases && (n = n.replaceAll(/[a-z]{3}/gi, (r) => {
    let i = Lc[r.toLowerCase()];
    if (i === void 0) throw new Error(`Unknown alias ${r}`);
    return i.toString();
  })), !e.validChars.test(n)) throw new Error("Invalid characters");
  return qc(n.replaceAll(/[*?]/g, `${e.min}-${e.max}`), e);
}
function qc(t, e) {
  let n = [];
  for (let r of t.split(",")) {
    if (n.length > Uc) throw new Error("Too many values");
    if (r.length === 0) throw new Error("Empty list value");
    let i = $c(r, e);
    if (Array.isArray(i)) n.push(...i);
    else if (e.chars.some((o) => i.toString().includes(o))) n.push(i);
    else {
      let o = Number.parseInt(i.toString(), 10);
      if (!(o >= e.min && o <= e.max)) throw new Error("Value out of range");
      n.push(e.dayOfWeek ? o % 7 : i);
    }
  }
  return n;
}
function $c(t, e) {
  let n = t.split("/");
  if (n.length > 2) throw new Error("Invalid repeat");
  if (n.length === 2) {
    let r = n[0].includes("-") ? n[0] : `${n[0]}-${e.max}`;
    return Ko(r, Number.parseInt(n[1], 10), e);
  }
  return Ko(t, 1, e);
}
function Ko(t, e, n) {
  let r = t.split("-");
  if (r.length <= 1) return Number.isNaN(+t) ? t : +t;
  let [i, o] = r.map((a) => Number.parseInt(a, 10));
  if (!(i >= n.min && o <= n.max) || i > o) throw new Error("Invalid range");
  if (Number.isNaN(e) || e <= 0) throw new Error("Invalid repeat interval");
  let s = [];
  n.dayOfWeek && o % 7 === 0 && (o - i) % e === 0 && s.push(0);
  for (let a = i; a <= o; a += e) s.includes(a) || s.push(a);
  return s;
}
function jc(t) {
  let e = t.split("#");
  if (e.length <= 1) return t;
  let n = Number(e.at(-1));
  if (/[,\-/]/.test(t) || e.length > 2 || !(n >= 1 && n <= 5)) throw new Error("Invalid nth day of week");
  return e[0];
}
function Hc(t, e) {
  for (let n of t) if (!(typeof n == "number" ? n >= e.min && n <= e.max : e.chars.some((i) => new RegExp(String.raw`^\d{0,2}${i}$`).test(n)))) throw new Error("Value out of range");
  if (new Set(t).size !== t.length) throw new Error("Duplicate values");
}
function st(t) {
  if (t.startsWith("T")) return t + "T00:00:00.000Z".substring(t.length);
  if (t.length <= 10) return t;
  try {
    return new Date(t).toISOString();
  } catch {
    return t;
  }
}
var xe = () => [];
function It(t) {
  return t instanceof B ? t.name : t instanceof pe && t.left instanceof B && t.right instanceof B ? t.left.name + "." + t.right.name : "";
}
var U = { empty: (t, e) => x(e.every((n) => A(n.value))), hasValue: (t, e) => x(e.length !== 0), exists: (t, e, n) => n ? x(e.some((r) => Y(n.eval(t, [r])))) : x(e.length > 0 && e.every((r) => !A(r.value))), all: (t, e, n) => x(e.every((r) => Y(n.eval(t, [r])))), allTrue: (t, e) => {
  for (let n of e) if (!n.value) return x(false);
  return x(true);
}, anyTrue: (t, e) => {
  for (let n of e) if (n.value) return x(true);
  return x(false);
}, allFalse: (t, e) => {
  for (let n of e) if (n.value) return x(false);
  return x(true);
}, anyFalse: (t, e) => {
  for (let n of e) if (!n.value) return x(true);
  return x(false);
}, subsetOf: (t, e, n) => {
  if (e.length === 0) return x(true);
  let r = n.eval(t, qe(t));
  if (r.length === 0) return x(false);
  let i = new Set(r.map((o) => o.value));
  return x(e.every((o) => Pt(i, o.value)));
}, supersetOf: (t, e, n) => {
  let r = n.eval(t, qe(t));
  if (r.length === 0) return x(true);
  if (e.length === 0) return x(false);
  let i = new Set(e.map((o) => o.value));
  return x(r.every((o) => Pt(i, o.value)));
}, count: (t, e) => [{ type: p.integer, value: e.length }], distinct: (t, e) => {
  let n = [], r = /* @__PURE__ */ new Set();
  for (let i of e) {
    let o = i.value;
    Pt(r, o) || (r.add(o), n.push(i));
  }
  return n;
}, isDistinct: (t, e) => x(e.length === U.distinct(t, e).length), where: (t, e, n) => e.filter((r) => Y(n.eval(t, [r]))), select: (t, e, n) => e.flatMap((r) => n.eval({ parent: t, variables: { $this: r } }, [r])), repeat: xe, ofType: (t, e, n) => {
  let r = It(n);
  return r ? e.filter((i) => nt(i, r)) : [];
}, single: (t, e) => {
  if (e.length > 1) throw new Error("Expected input length one for single()");
  return e.length === 0 ? [] : e.slice(0, 1);
}, first: (t, e) => e.length === 0 ? [] : e.slice(0, 1), last: (t, e) => e.length === 0 ? [] : e.slice(-1, e.length), tail: (t, e) => e.length === 0 ? [] : e.slice(1, e.length), skip: (t, e, n) => {
  let r = n.eval(t, e)[0]?.value;
  if (typeof r != "number") throw new TypeError("Expected a number for skip(num)");
  return r >= e.length ? [] : r <= 0 ? e : e.slice(r, e.length);
}, take: (t, e, n) => {
  let r = n.eval(t, e)[0]?.value;
  if (typeof r != "number") throw new TypeError("Expected a number for take(num)");
  return r <= 0 ? [] : e.slice(0, r);
}, intersect: (t, e, n) => {
  if (!n) return e;
  let r = n.eval(t, qe(t)), i = new Set(r.map((a) => a.value)), o = /* @__PURE__ */ new Set(), s = [];
  for (let a of e) Pt(i, a.value) && !o.has(a.value) && (o.add(a.value), s.push(a));
  return s;
}, exclude: (t, e, n) => {
  if (!n) return e;
  let r = n.eval(t, qe(t)), i = new Set(r.map((s) => s.value)), o = [];
  for (let s of e) Pt(i, s.value) || o.push(s);
  return o;
}, union: (t, e, n) => {
  if (!n) return e;
  let r = n.eval(t, qe(t));
  return on([...e, ...r]);
}, combine: (t, e, n) => {
  if (!n) return e;
  let r = n.eval(t, qe(t));
  return [...e, ...r];
}, htmlChecks: (t, e, n) => [C(true)], iif: (t, e, n, r, i) => {
  let o = n.eval(t, e);
  if (o.length > 1 || o.length === 1 && typeof o[0].value != "boolean") throw new Error("Expected criterion to evaluate to a Boolean");
  return Y(o) ? r.eval(t, e) : i ? i.eval(t, e) : [];
}, toBoolean: (t, e) => {
  if (e.length === 0) return [];
  let [{ value: n }] = le(e, 1);
  if (typeof n == "boolean") return [{ type: p.boolean, value: n }];
  if (typeof n == "number" && (n === 0 || n === 1)) return x(!!n);
  if (typeof n == "string") {
    let r = n.toLowerCase();
    if (["true", "t", "yes", "y", "1", "1.0"].includes(r)) return x(true);
    if (["false", "f", "no", "n", "0", "0.0"].includes(r)) return x(false);
  }
  return [];
}, convertsToBoolean: (t, e) => e.length === 0 ? [] : x(U.toBoolean(t, e).length === 1), toInteger: (t, e) => {
  if (e.length === 0) return [];
  let [{ value: n }] = le(e, 1);
  return typeof n == "number" ? [{ type: p.integer, value: n }] : typeof n == "string" && /^[+-]?\d+$/.exec(n) ? [{ type: p.integer, value: Number.parseInt(n, 10) }] : typeof n == "boolean" ? [{ type: p.integer, value: n ? 1 : 0 }] : [];
}, convertsToInteger: (t, e) => e.length === 0 ? [] : x(U.toInteger(t, e).length === 1), toDate: (t, e) => {
  if (e.length === 0) return [];
  let [{ value: n }] = le(e, 1);
  return typeof n == "string" && /^\d{4}(-\d{2}(-\d{2})?)?/.exec(n) ? [{ type: p.date, value: st(n) }] : [];
}, convertsToDate: (t, e) => e.length === 0 ? [] : x(U.toDate(t, e).length === 1), toDateTime: (t, e) => {
  if (e.length === 0) return [];
  let [{ value: n }] = le(e, 1);
  return typeof n == "string" && /^\d{4}(-\d{2}(-\d{2})?)?/.exec(n) ? [{ type: p.dateTime, value: st(n) }] : [];
}, convertsToDateTime: (t, e) => e.length === 0 ? [] : x(U.toDateTime(t, e).length === 1), toDecimal: (t, e) => {
  if (e.length === 0) return [];
  let [{ value: n }] = le(e, 1);
  return typeof n == "number" ? [{ type: p.decimal, value: n }] : typeof n == "string" && /^-?\d{1,9}(\.\d{1,9})?$/.exec(n) ? [{ type: p.decimal, value: Number.parseFloat(n) }] : typeof n == "boolean" ? [{ type: p.decimal, value: n ? 1 : 0 }] : [];
}, convertsToDecimal: (t, e) => e.length === 0 ? [] : x(U.toDecimal(t, e).length === 1), toQuantity: (t, e) => {
  if (e.length === 0) return [];
  let [{ value: n }] = le(e, 1);
  return N(n) ? [{ type: p.Quantity, value: n }] : typeof n == "number" ? [{ type: p.Quantity, value: { value: n, unit: "1" } }] : typeof n == "string" && /^-?\d{1,9}(\.\d{1,9})?/.exec(n) ? [{ type: p.Quantity, value: { value: Number.parseFloat(n), unit: "1" } }] : typeof n == "boolean" ? [{ type: p.Quantity, value: { value: n ? 1 : 0, unit: "1" } }] : [];
}, convertsToQuantity: (t, e) => e.length === 0 ? [] : x(U.toQuantity(t, e).length === 1), toString: (t, e) => {
  if (e.length === 0) return [];
  let [{ value: n }] = le(e, 1);
  return n == null ? [] : N(n) ? [{ type: p.string, value: `${n.value} '${n.unit}'` }] : [{ type: p.string, value: n.toString() }];
}, convertsToString: (t, e) => e.length === 0 ? [] : x(U.toString(t, e).length === 1), toTime: (t, e) => {
  if (e.length === 0) return [];
  let [{ value: n }] = le(e, 1);
  if (typeof n == "string") {
    let r = /^T?(\d{2}(:\d{2}(:\d{2})?)?)/.exec(n);
    if (r) return [{ type: p.time, value: st("T" + r[1]) }];
  }
  return [];
}, convertsToTime: (t, e) => e.length === 0 ? [] : x(U.toTime(t, e).length === 1), indexOf: (t, e, n) => G((r, i) => r.indexOf(i), t, e, n), substring: (t, e, n, r) => G((i, o, s) => {
  let a = o, u = s ? a + s : i.length;
  return a < 0 || a >= i.length ? void 0 : i.substring(a, u);
}, t, e, n, r), startsWith: (t, e, n) => G((r, i) => r.startsWith(i), t, e, n), endsWith: (t, e, n) => G((r, i) => r.endsWith(i), t, e, n), contains: (t, e, n) => G((r, i) => r.includes(i), t, e, n), upper: (t, e) => G((n) => n.toUpperCase(), t, e), lower: (t, e) => G((n) => n.toLowerCase(), t, e), replace: (t, e, n, r) => G((i, o, s) => i.replaceAll(o, s), t, e, n, r), matches: (t, e, n) => G((r, i) => !!new RegExp(i).exec(r), t, e, n), replaceMatches: (t, e, n, r) => G((i, o, s) => i.replaceAll(new RegExp(o, "g"), s.replaceAll(/\$\{(\w+)\}/g, "$<$1>")), t, e, n, r), length: (t, e) => G((n) => n.length, t, e), toChars: (t, e) => G((n) => n ? n.split("") : void 0, t, e), encode: xe, decode: xe, escape: xe, unescape: xe, trim: xe, split: xe, join: (t, e, n) => {
  let r = n?.eval(t, qe(t))[0]?.value ?? "";
  if (typeof r != "string") throw new TypeError("Separator must be a string.");
  return [{ type: p.string, value: e.map((i) => i.value?.toString() ?? "").join(r) }];
}, abs: (t, e) => de(Math.abs, t, e), ceiling: (t, e) => de(Math.ceil, t, e), exp: (t, e) => de(Math.exp, t, e), floor: (t, e) => de(Math.floor, t, e), ln: (t, e) => de(Math.log, t, e), log: (t, e, n) => de((r, i) => Math.log(r) / Math.log(i), t, e, n), power: (t, e, n) => de(Math.pow, t, e, n), round: (t, e, ...n) => de((r, i = 0) => {
  if (typeof i != "number" || i < 0) throw new Error("Invalid precision provided to round()");
  let o = Math.pow(10, i);
  return Math.round(r * o) / o;
}, t, e, ...n), sqrt: (t, e) => de(Math.sqrt, t, e), truncate: (t, e) => de((n) => Math.trunc(n), t, e), children: xe, descendants: xe, trace: (t, e, n) => e, now: () => [{ type: p.dateTime, value: (/* @__PURE__ */ new Date()).toISOString() }], timeOfDay: () => [{ type: p.time, value: (/* @__PURE__ */ new Date()).toISOString().substring(11) }], today: () => [{ type: p.date, value: (/* @__PURE__ */ new Date()).toISOString().substring(0, 10) }], between: (t, e, n, r, i) => {
  let o = U.toDateTime(t, n.eval(t, e));
  if (o.length === 0) throw new Error("Invalid start date");
  let s = U.toDateTime(t, r.eval(t, e));
  if (s.length === 0) throw new Error("Invalid end date");
  let a = i.eval(t, e)[0]?.value;
  if (a !== "years" && a !== "months" && a !== "days") throw new Error("Invalid units");
  let u = un(o[0].value, s[0].value);
  return [{ type: p.Quantity, value: { value: u[a], unit: a } }];
}, is: (t, e, n) => {
  let r = It(n);
  return r ? e.map((i) => ({ type: p.boolean, value: nt(i, r) })) : [];
}, not: (t, e) => U.toBoolean(t, e).map((n) => ({ type: p.boolean, value: !n.value })), resolve: (t, e) => e.map((n) => {
  let r = n.value, i;
  if (typeof r == "string") i = r;
  else if (typeof r == "object") {
    let o = r;
    if (o.resource) return C(o.resource);
    o.reference ? i = o.reference : o.type && o.identifier && (i = `${o.type}?identifier=${o.identifier.system}|${o.identifier.value}`);
  }
  if (i?.includes("?")) {
    let [o] = i.split("?");
    return { type: o, value: { resourceType: o } };
  }
  if (i?.includes("/")) {
    let [o, s] = i.split("/");
    return { type: o, value: { resourceType: o, id: s } };
  }
  return { type: p.BackboneElement, value: void 0 };
}).filter((n) => !!n.value), as: (t, e, n) => {
  let r = It(n);
  if (!r) throw new Error(`Expected a valid type identifier as the right operand of 'as', but found ${n.toString()}`);
  let i = L(e);
  return i && nt(i, r) ? [i] : [];
}, type: (t, e) => e.map(({ value: n }) => typeof n == "boolean" ? { type: p.BackboneElement, value: { namespace: "System", name: "Boolean" } } : typeof n == "number" ? { type: p.BackboneElement, value: { namespace: "System", name: "Integer" } } : V(n) ? { type: p.BackboneElement, value: { namespace: "FHIR", name: n.resourceType } } : { type: p.BackboneElement, value: null }), conformsTo: (t, e, n) => {
  let r = n.eval(t, e)[0].value;
  if (!r.startsWith("http://hl7.org/fhir/StructureDefinition/")) throw new Error("Expected a StructureDefinition URL");
  let i = r.replace("http://hl7.org/fhir/StructureDefinition/", "");
  return e.map((o) => ({ type: p.boolean, value: o.value?.resourceType === i }));
}, getResourceKey: (t, e) => {
  let n = e[0]?.value;
  return n?.id ? [{ type: p.id, value: n.id }] : [];
}, getReferenceKey: (t, e, n) => {
  let r = e[0]?.value;
  if (!r?.reference) return [];
  let i = "";
  return n instanceof B && (i = n.name), i && !r.reference.startsWith(i + "/") ? [] : [{ type: p.id, value: ie(r) }];
}, isValidCron: (t, e) => G(Yo, t, e), extension: (t, e, n) => {
  let r = n.eval(t, e)[0].value;
  return e.flatMap((i) => Et(i.value, r).map((o) => ({ type: p.Extension, value: o })));
} };
function G(t, e, n, ...r) {
  if (n.length === 0) return [];
  let [{ value: i }] = le(n, 1);
  if (typeof i != "string") throw new TypeError("String function cannot be called with non-string");
  let o = r.map((a) => a?.eval(e, n)[0]?.value), s = t(i, ...o);
  return s === void 0 ? [] : Array.isArray(s) ? s.map(C) : [C(s)];
}
function de(t, e, n, ...r) {
  if (n.length === 0) return [];
  let [{ value: i }] = le(n, 1), o = N(i), s = o ? i.value : i;
  if (typeof s != "number") throw new TypeError("Math function cannot be called with non-number");
  let a = t(s, ...r.map((l) => l.eval(e, n)[0]?.value)), u = o ? p.Quantity : n[0].type, d = o ? { ...i, value: a } : a;
  return [{ type: u, value: d }];
}
function le(t, e) {
  if (t.length !== e) throw new Error(`Expected ${e} arguments`);
  for (let n of t) if (n == null) throw new Error("Expected non-null argument");
  return t;
}
function qe(t) {
  let e = t;
  for (; e.parent?.variables.$this; ) e = e.parent;
  return [e.variables.$this];
}
function Pt(t, e) {
  return !Number.isNaN(e) && t.has(e);
}
var we = class {
  constructor(e, n) {
    c(this, "original");
    c(this, "child");
    this.original = e, this.child = n;
  }
  eval(e, n) {
    try {
      if (n.length > 0) {
        let r = [];
        for (let i of n) r.push(this.child.eval({ parent: e, variables: { $this: i } }, [i]));
        return r.flat();
      } else return this.child.eval(e, []);
    } catch (r) {
      throw new Error(`FhirPathError on "${this.original}": ${r}`, { cause: r });
    }
  }
  toString() {
    return this.child.toString();
  }
};
var Z = class {
  constructor(e) {
    c(this, "value");
    this.value = e;
  }
  eval() {
    return [this.value];
  }
  toString() {
    let e = this.value.value;
    return typeof e == "string" ? `'${e}'` : e.toString();
  }
};
var B = class {
  constructor(e) {
    c(this, "name");
    this.name = e;
  }
  eval(e, n) {
    if (this.name === "$this") return n;
    let r = this.getVariable(e);
    if (r) return [r];
    if (this.name.startsWith("%")) throw new Error(`Undefined variable ${this.name}`);
    return n.flatMap((i) => this.evalValue(i)).filter((i) => i?.value !== void 0);
  }
  getVariable(e) {
    let n = e.variables[this.name];
    if (n !== void 0) return n;
    if (e.parent) return this.getVariable(e.parent);
  }
  evalValue(e) {
    let n = e.value;
    if (!(!n || typeof n != "object")) return V(n, this.name) ? ("path" in e || (e.path = n.resourceType), e) : Tr(e, this.name);
  }
  toString() {
    return this.name;
  }
};
var fn = class {
  eval() {
    return [];
  }
  toString() {
    return "{}";
  }
};
var mn = class extends $t {
  constructor(n, r, i) {
    super(n, r);
    c(this, "impl");
    this.impl = i;
  }
  eval(n, r) {
    return this.impl(this.child.eval(n, r));
  }
  toString() {
    return this.operator + this.child.toString();
  }
};
var Ae = class extends w {
  constructor(e, n) {
    super("as", e, n);
  }
  eval(e, n) {
    return U.as(e, this.left.eval(e, n), this.right);
  }
};
var $ = class extends w {
  constructor(n, r, i, o) {
    super(n, r, i);
    c(this, "impl");
    this.impl = o;
  }
  eval(n, r) {
    let i = this.left.eval(n, r), o = this.right.eval(n, r);
    if (i.length < 1 || o.length < 1) return [];
    let s = L(i)?.value, a = L(o)?.value, u = N(s) ? s.value : s, d = N(a) ? a.value : a, l = this.impl(u, d);
    return typeof l == "boolean" ? x(l) : N(s) ? [{ type: p.Quantity, value: { ...s, value: l } }] : [C(l)];
  }
};
var Xo = Object.freeze({ type: "string", value: "" });
var hn = class extends w {
  constructor(e, n) {
    super("&", e, n);
  }
  eval(e, n) {
    let r = L(this.left.eval(e, n)) ?? Xo, i = L(this.right.eval(e, n)) ?? Xo;
    if (typeof r.value != "string") throw new Error(`Expected string operand for &, but got ${r.type}`);
    if (typeof i.value != "string") throw new Error(`Expected string operand for &, but got ${i.type}`);
    return [{ type: p.string, value: r.value + i.value }];
  }
};
var gn = class extends w {
  constructor(e, n) {
    super("contains", e, n);
  }
  eval(e, n) {
    let r = this.left.eval(e, n), i = this.right.eval(e, n);
    return x(r.some((o) => o.value === i[0].value));
  }
};
var yn = class extends w {
  constructor(e, n) {
    super("in", e, n);
  }
  eval(e, n) {
    let r = L(this.left.eval(e, n)), i = this.right.eval(e, n);
    return r ? x(i.some((o) => Tt(r, o)[0].value)) : [];
  }
};
var pe = class extends w {
  constructor(e, n) {
    super(".", e, n);
  }
  eval(e, n) {
    return this.right.eval(e, this.left.eval(e, n));
  }
  toString() {
    return `${this.left.toString()}.${this.right.toString()}`;
  }
};
var $e = class extends w {
  constructor(e, n) {
    super("|", e, n);
  }
  eval(e, n) {
    let r = this.left.eval(e, n), i = this.right.eval(e, n);
    return on([...r, ...i]);
  }
};
var xn = class extends w {
  constructor(e, n) {
    super("=", e, n);
  }
  eval(e, n) {
    let r = this.left.eval(e, n), i = this.right.eval(e, n);
    return go(r, i);
  }
};
var vn = class extends w {
  constructor(e, n) {
    super("!=", e, n);
  }
  eval(e, n) {
    let r = this.left.eval(e, n), i = this.right.eval(e, n);
    return yo(r, i);
  }
};
var Sn = class extends w {
  constructor(e, n) {
    super("~", e, n);
  }
  eval(e, n) {
    let r = this.left.eval(e, n), i = this.right.eval(e, n);
    return wr(r, i);
  }
};
var Tn = class extends w {
  constructor(e, n) {
    super("!~", e, n);
  }
  eval(e, n) {
    let r = this.left.eval(e, n), i = this.right.eval(e, n);
    return ho(wr(r, i));
  }
};
var je = class extends w {
  constructor(e, n) {
    super("is", e, n);
  }
  eval(e, n) {
    let r = this.left.eval(e, n);
    if (r.length !== 1) return [];
    let i = It(this.right);
    return i ? x(nt(r[0], i)) : [];
  }
};
var bn = class extends w {
  constructor(e, n) {
    super("and", e, n);
  }
  eval(e, n) {
    let r = L(this.left.eval(e, n), "boolean"), i = L(this.right.eval(e, n), "boolean");
    return r?.value === true && i?.value === true ? x(true) : r?.value === false || i?.value === false ? x(false) : [];
  }
};
var En = class extends w {
  constructor(e, n) {
    super("or", e, n);
  }
  eval(e, n) {
    let r = L(this.left.eval(e, n), "boolean"), i = L(this.right.eval(e, n), "boolean");
    return r?.value === false && i?.value === false ? x(false) : r?.value || i?.value ? x(true) : [];
  }
};
var Rn = class extends w {
  constructor(e, n) {
    super("xor", e, n);
  }
  eval(e, n) {
    let r = L(this.left.eval(e, n), "boolean"), i = L(this.right.eval(e, n), "boolean");
    return !r || !i ? [] : x(r.value !== i.value);
  }
};
var Cn = class extends w {
  constructor(e, n) {
    super("implies", e, n);
  }
  eval(e, n) {
    let r = L(this.left.eval(e, n), "boolean"), i = L(this.right.eval(e, n), "boolean");
    return i?.value === true || r?.value === false ? x(true) : !r || !i ? [] : x(false);
  }
};
var fe = class {
  constructor(e, n) {
    c(this, "name");
    c(this, "args");
    this.name = e, this.args = n;
  }
  eval(e, n) {
    let r = U[this.name];
    if (!r) throw new Error("Unrecognized function: " + this.name);
    return r(e, n, ...this.args);
  }
  toString() {
    return `${this.name}(${this.args.map((e) => e.toString()).join(", ")})`;
  }
};
var He = class {
  constructor(e, n) {
    c(this, "left");
    c(this, "expr");
    this.left = e, this.expr = n;
  }
  eval(e, n) {
    let r = this.expr.eval(e, n);
    if (r.length !== 1) return [];
    let i = r[0].value;
    if (typeof i != "number") throw new Error("Invalid indexer expression: should return integer}");
    let o = this.left.eval(e, n);
    return i in o ? [o[i]] : [];
  }
  toString() {
    return `${this.left.toString()}[${this.expr.toString()}]`;
  }
};
var Gc = ["year", "years", "month", "months", "week", "weeks", "day", "days", "hour", "hours", "minute", "minutes", "second", "seconds", "millisecond", "milliseconds"];
var Qc = /^\d{4}-\d{2}[\dT:.+\-Z]*(?=[\s)\]]|$)/;
var zc = { "'": "'", '"': '"', "`": "`", r: "\r", n: `
`, t: "	", f: "\f", "\\": "\\" };
var Oe = class {
  constructor(e, n, r, i) {
    c(this, "str");
    c(this, "keywords");
    c(this, "operators");
    c(this, "dateTimeLiterals");
    c(this, "symbolRegex");
    c(this, "result", []);
    c(this, "pos", { index: 0, line: 1, column: 0 });
    c(this, "markStack", []);
    this.str = e, this.keywords = n, this.operators = r, this.dateTimeLiterals = !!i?.dateTimeLiterals, this.symbolRegex = i?.symbolRegex ?? /[$\w%]/;
  }
  tokenize() {
    for (; this.pos.index < this.str.length; ) {
      let e = this.consumeToken();
      e && this.result.push(e);
    }
    return this.result;
  }
  prevToken() {
    return this.result.slice(-1)[0];
  }
  peekToken() {
    this.mark();
    let e = this.consumeToken();
    return this.reset(), e;
  }
  consumeToken() {
    this.consumeWhitespace();
    let e = this.curr();
    if (!e) return;
    this.mark();
    let n = this.peek();
    return e === "/" && n === "*" ? this.consumeMultiLineComment() : e === "/" && n === "/" ? this.consumeSingleLineComment() : e === "'" || e === '"' || e === "`" ? this.consumeString(e) : e === "@" ? this.consumeDateTime() : /\d/.exec(e) ? this.consumeNumber() : /\w/.exec(e) ? this.consumeSymbol() : (e === "$" || e === "%") && /\w/.exec(n) ? this.consumeSymbol() : (e === "$" || e === "%") && (n === "'" || n === '"' || n === "`") ? this.consumeQuotedSymbol(n) : this.consumeOperator();
  }
  consumeWhitespace() {
    this.consumeWhile(() => /\s/.exec(this.curr()));
  }
  consumeMultiLineComment() {
    let e = this.pos.index;
    return this.consumeWhile(() => this.curr() !== "*" || this.peek() !== "/"), this.advance(), this.advance(), this.buildToken("Comment", this.str.substring(e, this.pos.index));
  }
  consumeSingleLineComment() {
    return this.buildToken("Comment", this.consumeWhile(() => this.curr() !== `
`));
  }
  consumeString(e) {
    this.advance();
    let n = "", r;
    for (; r = this.consumeChar(e); ) n += r;
    let i = this.buildToken(e === "`" ? "Symbol" : "String", n);
    return this.advance(), i;
  }
  consumeChar(e) {
    let n = this.curr();
    if (n === "\\") {
      this.advance();
      let r = this.curr(), i = zc[r];
      if (i !== void 0) return this.advance(), i;
      if (r === "u") {
        this.advance();
        let o = /^[0-9a-fA-F]{4}$/.exec(this.str.substring(this.pos.index, this.pos.index + 4))?.[0];
        return o ? (this.advance(), this.advance(), this.advance(), this.advance(), String.fromCodePoint(Number.parseInt(o, 16))) : "u";
      }
      return this.consumeChar(e);
    }
    return n === e || !n ? "" : (this.advance(), n);
  }
  consumeQuotedSymbol(e) {
    this.mark();
    let n = this.pos.index;
    this.advance(), this.consumeString(e);
    let r = this.str.substring(n, this.pos.index);
    return this.buildToken("Symbol", r);
  }
  consumeDateTime() {
    this.advance();
    let e = this.pos.index;
    this.consumeWhile(() => /[\d-]/.exec(this.curr()));
    let n = false, r = false;
    if (this.curr() === "T" && (n = true, this.advance(), this.consumeWhile(() => /[\d:]/.exec(this.curr())), this.curr() === "." && /\d/.exec(this.peek()) && (this.advance(), this.consumeWhile(() => /\d/.exec(this.curr()))), this.curr() === "Z" ? (r = true, this.advance()) : (this.curr() === "+" || this.curr() === "-") && (r = true, this.advance(), this.consumeWhile(() => /[\d:]/.exec(this.curr())))), this.pos.index === e) throw new Error("Invalid DateTime literal");
    let i = this.str.substring(e, this.pos.index);
    return i.endsWith("T") ? i = i.substring(0, i.length - 1) : !i.startsWith("T") && n && !r && (i += "Z"), this.buildToken("DateTime", i);
  }
  consumeNumber() {
    let e = this.pos.index, n = "Number";
    this.consumeWhile(() => /\d/.exec(this.curr())), this.curr() === "." && /\d/.exec(this.peek()) && (this.advance(), this.consumeWhile(() => /\d/.exec(this.curr())));
    let r = this.curr();
    if (r === "-" && this.dateTimeLiterals) return Qc.test(this.str.substring(e)) ? (this.pos.index = e - 1, this.consumeDateTime()) : this.consumeUnquotedString(e);
    if (r === " ") Jc(this.peekToken()) && (n = "Quantity", this.consumeToken());
    else if (r && /[a-zA-Z_$]/.exec(r)) return this.consumeUnquotedString(e);
    return this.buildToken(n, this.str.substring(e, this.pos.index));
  }
  consumeUnquotedString(e) {
    return this.pos.index = e, this.buildToken("String", this.consumeWhile(() => this.symbolRegex.exec(this.curr())));
  }
  consumeSymbol() {
    let e = this.consumeWhile(() => this.symbolRegex.exec(this.curr()));
    return this.prevToken()?.value !== "." && this.keywords.includes(e) ? this.buildToken(e, e) : this.buildToken("Symbol", e);
  }
  consumeOperator() {
    let e = this.curr(), n = this.peek(), r = e + n;
    return this.operators.includes(r) ? (this.advance(), this.advance(), this.buildToken(r, r)) : (this.advance(), this.buildToken(e, e));
  }
  consumeWhile(e) {
    let n = this.pos.index;
    for (; this.pos.index < this.str.length && e(); ) this.advance();
    return this.str.substring(n, this.pos.index);
  }
  curr() {
    return this.str[this.pos.index];
  }
  peek() {
    return this.str[this.pos.index + 1] ?? "";
  }
  mark() {
    this.markStack.push({ ...this.pos });
  }
  reset() {
    let e = this.markStack.pop();
    if (!e) throw new Error("No mark to reset to");
    this.pos.index = e.index, this.pos.line = e.line, this.pos.column = e.column;
  }
  advance() {
    this.pos.index++, this.curr() === `
` ? (this.pos.line++, this.pos.column = 0) : this.pos.column++;
  }
  buildToken(e, n) {
    let r = this.markStack.pop();
    if (!r) throw new Error("No mark for token");
    return { id: e, value: n, ...r };
  }
};
function Jc(t) {
  return !!(t && (t.id === "String" || t.id === "Symbol" && Gc.includes(t.value)));
}
var wt = ["true", "false"];
var At = ["!=", "!~", "<=", ">=", "{}", "->"];
function Zo(t) {
  return new Oe(t, wt, At).tokenize();
}
var b = { FunctionCall: 0, Dot: 1, Indexer: 2, UnaryAdd: 3, UnarySubtract: 3, Multiply: 4, Divide: 4, IntegerDivide: 4, Modulo: 4, Add: 5, Subtract: 5, Ampersand: 5, Is: 6, As: 6, Union: 7, GreaterThan: 8, GreaterThanOrEquals: 8, LessThan: 8, LessThanOrEquals: 8, Equals: 9, Equivalent: 9, NotEquals: 9, NotEquivalent: 9, In: 10, Contains: 10, And: 11, Xor: 12, Or: 12, Implies: 13, Arrow: 100, Semicolon: 200 };
var Kc = { parse(t) {
  let e = t.consumeAndParse();
  if (!t.match(")")) throw new Error("Parse error: expected `)` got `" + t.peek()?.value + "`");
  return e;
} };
var Yc = { parse(t, e) {
  let n = t.consumeAndParse();
  if (!t.match("]")) throw new Error("Parse error: expected `]`");
  return new He(e, n);
}, precedence: b.Indexer };
var Xc = { parse(t, e) {
  if (!(e instanceof B)) throw new Error("Unexpected parentheses");
  let n = [];
  for (; !t.match(")"); ) n.push(t.consumeAndParse()), t.match(",");
  return new fe(e.name, n);
}, precedence: b.FunctionCall };
function Zc(t) {
  let e = t.split(" "), n = Number.parseFloat(e[0]), r = e[1];
  return r?.startsWith("'") && r.endsWith("'") ? r = r.substring(1, r.length - 1) : r = "{" + r + "}", { value: n, unit: r };
}
function Ot() {
  return new jt().registerPrefix("String", { parse: (t, e) => new Z({ type: p.string, value: e.value }) }).registerPrefix("DateTime", { parse: (t, e) => new Z({ type: p.dateTime, value: st(e.value) }) }).registerPrefix("Quantity", { parse: (t, e) => new Z({ type: p.Quantity, value: Zc(e.value) }) }).registerPrefix("Number", { parse: (t, e) => new Z({ type: e.value.includes(".") ? p.decimal : p.integer, value: Number.parseFloat(e.value) }) }).registerPrefix("true", { parse: () => new Z({ type: p.boolean, value: true }) }).registerPrefix("false", { parse: () => new Z({ type: p.boolean, value: false }) }).registerPrefix("Symbol", { parse: (t, e) => new B(e.value) }).registerPrefix("{}", { parse: () => new fn() }).registerPrefix("(", Kc).registerInfix("[", Yc).registerInfix("(", Xc).prefix("+", b.UnaryAdd, (t, e) => new mn("+", e, (n) => n)).prefix("-", b.UnarySubtract, (t, e) => new $("-", e, e, (n, r) => -r)).infixLeft(".", b.Dot, (t, e, n) => new pe(t, n)).infixLeft("/", b.Divide, (t, e, n) => new $("/", t, n, (r, i) => r / i)).infixLeft("*", b.Multiply, (t, e, n) => new $("*", t, n, (r, i) => r * i)).infixLeft("+", b.Add, (t, e, n) => new $("+", t, n, (r, i) => r + i)).infixLeft("-", b.Subtract, (t, e, n) => new $("-", t, n, (r, i) => r - i)).infixLeft("|", b.Union, (t, e, n) => new $e(t, n)).infixLeft("=", b.Equals, (t, e, n) => new xn(t, n)).infixLeft("!=", b.NotEquals, (t, e, n) => new vn(t, n)).infixLeft("~", b.Equivalent, (t, e, n) => new Sn(t, n)).infixLeft("!~", b.NotEquivalent, (t, e, n) => new Tn(t, n)).infixLeft("<", b.LessThan, (t, e, n) => new $("<", t, n, (r, i) => r < i)).infixLeft("<=", b.LessThanOrEquals, (t, e, n) => new $("<=", t, n, (r, i) => r <= i)).infixLeft(">", b.GreaterThan, (t, e, n) => new $(">", t, n, (r, i) => r > i)).infixLeft(">=", b.GreaterThanOrEquals, (t, e, n) => new $(">=", t, n, (r, i) => r >= i)).infixLeft("&", b.Ampersand, (t, e, n) => new hn(t, n)).infixLeft("and", b.And, (t, e, n) => new bn(t, n)).infixLeft("as", b.As, (t, e, n) => new Ae(t, n)).infixLeft("contains", b.Contains, (t, e, n) => new gn(t, n)).infixLeft("div", b.Divide, (t, e, n) => new $("div", t, n, (r, i) => Math.trunc(r / i))).infixLeft("in", b.In, (t, e, n) => new yn(t, n)).infixLeft("is", b.Is, (t, e, n) => new je(t, n)).infixLeft("mod", b.Modulo, (t, e, n) => new $("mod", t, n, (r, i) => r % i)).infixLeft("or", b.Or, (t, e, n) => new En(t, n)).infixLeft("xor", b.Xor, (t, e, n) => new Rn(t, n)).infixLeft("implies", b.Implies, (t, e, n) => new Cn(t, n));
}
var eu = Ot();
function Pn(t) {
  return new we(t, eu.construct(Zo(t)).consumeAndParse());
}
function $h(t, e, n = {}, r = void 0) {
  let i = Array.isArray(e) ? e : [e];
  for (let o = 0; o < i.length; o++) {
    let s = i[o];
    typeof s == "object" && "type" in s && "value" in s || (i[o] = C(i[o]));
  }
  return k(t, i, n, r).map((o) => o.value);
}
function k(t, e, n = {}, r = void 0) {
  let i;
  if (typeof t == "string") {
    let o = r?.get(t);
    i = o ?? Pn(t), r && !o && r.set(t, i);
  } else i = t;
  return i.eval({ variables: n }, e).map((o) => {
    let s = { type: o.type, value: o.value?.valueOf() };
    return "path" in o && (s.path = o.path), s;
  });
}
var g = { EQUALS: "eq", NOT_EQUALS: "ne", GREATER_THAN: "gt", LESS_THAN: "lt", GREATER_THAN_OR_EQUALS: "ge", LESS_THAN_OR_EQUALS: "le", STARTS_AFTER: "sa", ENDS_BEFORE: "eb", APPROXIMATELY: "ap", CONTAINS: "contains", STARTS_WITH: "sw", EXACT: "exact", TEXT: "text", NOT: "not", ABOVE: "above", BELOW: "below", IN: "in", NOT_IN: "not-in", OF_TYPE: "of-type", MISSING: "missing", PRESENT: "present", IDENTIFIER: "identifier", ITERATE: "iterate" };
var jr = { contains: g.CONTAINS, exact: g.EXACT, above: g.ABOVE, below: g.BELOW, text: g.TEXT, not: g.NOT, in: g.IN, "not-in": g.NOT_IN, "of-type": g.OF_TYPE, missing: g.MISSING, identifier: g.IDENTIFIER, iterate: g.ITERATE };
var Hr = { eq: g.EQUALS, ne: g.NOT_EQUALS, lt: g.LESS_THAN, le: g.LESS_THAN_OR_EQUALS, gt: g.GREATER_THAN, ge: g.GREATER_THAN_OR_EQUALS, sa: g.STARTS_AFTER, eb: g.ENDS_BEFORE, ap: g.APPROXIMATELY, sw: g.STARTS_WITH };
var cu = [g.MISSING, g.PRESENT];
var xu = new oe(1e3);
var Ge = { READ: "read", VREAD: "vread", UPDATE: "update", DELETE: "delete", HISTORY: "history", CREATE: "create", SEARCH: "search" };
var ku = [Ge.READ, Ge.VREAD, Ge.HISTORY, Ge.SEARCH];
var M = { CSS: "text/css", DICOM: "application/dicom", DICOM_JSON: "application/dicom+json", EVENT_STREAM: "text/event-stream", FAVICON: "image/vnd.microsoft.icon", FHIR_JSON: "application/fhir+json", FORM_URL_ENCODED: "application/x-www-form-urlencoded", HL7_V2: "x-application/hl7-v2+er7", HTML: "text/html", JAVASCRIPT: "text/javascript", JOSE: "application/jose", JSON: "application/json", JSON_PATCH: "application/json-patch+json", JWT: "application/jwt", LINKSET_JSON: "application/linkset+json", MULTIPART_FORM_DATA: "multipart/form-data", PNG: "image/png", SCIM_JSON: "application/scim+json", SVG: "image/svg+xml", TEXT: "text/plain", TYPESCRIPT: "text/typescript", PING: "x-application/ping", XML: "text/xml", CDA_XML: "application/cda+xml", OCTET_STREAM: "application/octet-stream" };
var ee = { Event: typeof globalThis.Event < "u" ? globalThis.Event : void 0, ErrorEvent: void 0, CloseEvent: void 0 };
var Qe = { maxReconnectionDelay: 1e4, minReconnectionDelay: 1e3 + Math.random() * 4e3, minUptime: 5e3, reconnectionDelayGrowFactor: 1.3, connectionTimeout: 4e3, maxRetries: 1 / 0, maxEnqueuedMessages: 1 / 0, startClosed: false, debug: false };
var Ts;
Ts = Symbol.toStringTag;
var id = [WebSocket.CLOSING, WebSocket.CLOSED];
var od = new oe(1e3);
var cd = M.FHIR_JSON + ", */*; q=0.1";
var Vd = [...At, "->", "<<", ">>", "=="];
var Ld = Ot().registerInfix("->", { precedence: b.Arrow }).registerInfix(";", { precedence: b.Semicolon });
var pl = Object.freeze({ implicitArrayCreation: true });
var ml = " ".repeat(2);
var hl = [...At, "eq", "ne", "co"];
var gl = { eq: g.EXACT, ne: g.NOT_EQUALS, co: g.CONTAINS, sw: g.STARTS_WITH, ew: void 0, gt: g.GREATER_THAN, lt: g.LESS_THAN, ge: g.GREATER_THAN_OR_EQUALS, le: g.LESS_THAN_OR_EQUALS, ap: g.APPROXIMATELY, sa: g.STARTS_AFTER, eb: g.ENDS_BEFORE, pr: g.PRESENT, po: void 0, ss: void 0, sb: void 0, in: g.IN, ni: g.NOT_IN, re: g.EQUALS, identifier: g.IDENTIFIER };
var xl = Ot();
var Ci = `${Ht}/fhir/StructureDefinition/patient-preferredPharmacy`;
var ra = `${er}/CodeSystem/v3-ParticipationType`;
var cp = { wk: 1440 * 7, d: 1440, h: 60, min: 1 };
/*!
 * Reconnecting WebSocket
 * by Pedro Ladaria <pedro.ladaria@gmail.com>
 * https://github.com/pladaria/reconnecting-websocket
 * License MIT
 *
 * Copy of "partysocket" from Partykit team, a fork of the original "Reconnecting WebSocket"
 * https://github.com/partykit/partykit/blob/main/packages/partysocket
 */

// deps/simple-statistics/pkg/dist/simple-statistics.mjs
function quantileSorted(x2, p2) {
  const idx = (x2.length - 1) * p2;
  if (x2.length === 0) {
    throw new Error("quantile requires at least one data point.");
  } else if (p2 < 0 || p2 > 1) {
    throw new Error("quantiles must be between 0 and 1");
  } else if (p2 === 1) {
    return x2[x2.length - 1];
  } else if (p2 === 0) {
    return x2[0];
  } else if (idx % 1 !== 0) {
    const lower = Math.floor(idx);
    const upper = Math.ceil(idx);
    const fraction = idx - lower;
    return x2[lower] + fraction * (x2[upper] - x2[lower]);
  } else {
    return x2[idx];
  }
}
function quickselect(arr, k2, left, right) {
  left = left || 0;
  if (right === void 0 || right === null) {
    right = arr.length - 1;
  }
  while (right > left) {
    if (right - left > 600) {
      const n = right - left + 1;
      const m = k2 - left + 1;
      const z = Math.log(n);
      const s = 0.5 * Math.exp(2 * z / 3);
      let sd = 0.5 * Math.sqrt(z * s * (n - s) / n);
      if (m - n / 2 < 0) sd *= -1;
      const newLeft = Math.max(left, Math.floor(k2 - m * s / n + sd));
      const newRight = Math.min(
        right,
        Math.floor(k2 + (n - m) * s / n + sd)
      );
      quickselect(arr, k2, newLeft, newRight);
    }
    const t = arr[k2];
    let i = left;
    let j2 = right;
    swap(arr, left, k2);
    if (arr[right] > t) swap(arr, left, right);
    while (i < j2) {
      swap(arr, i, j2);
      i++;
      j2--;
      while (arr[i] < t) i++;
      while (arr[j2] > t) j2--;
    }
    if (arr[left] === t) swap(arr, left, j2);
    else {
      j2++;
      swap(arr, j2, right);
    }
    if (j2 <= k2) left = j2 + 1;
    if (k2 <= j2) right = j2 - 1;
  }
}
function swap(arr, i, j2) {
  const tmp = arr[i];
  arr[i] = arr[j2];
  arr[j2] = tmp;
}
function quantile(x2, p2) {
  const copy = x2.slice();
  if (Array.isArray(p2)) {
    multiQuantileSelect(copy, p2);
    const results = [];
    for (let i = 0; i < p2.length; i++) {
      results[i] = quantileSorted(copy, p2[i]);
    }
    return results;
  } else {
    const idx = quantileIndex(copy.length, p2);
    quantileSelect(copy, idx, 0, copy.length - 1);
    return quantileSorted(copy, p2);
  }
}
function quantileSelect(arr, k2, left, right) {
  if (k2 % 1 === 0) {
    quickselect(arr, k2, left, right);
  } else {
    k2 = Math.floor(k2);
    quickselect(arr, k2, left, right);
    quickselect(arr, k2 + 1, k2 + 1, right);
  }
}
function multiQuantileSelect(arr, p2) {
  const positions = /* @__PURE__ */ new Set();
  for (let i = 0; i < p2.length; i++) {
    const idx = quantileIndex(arr.length, p2[i]);
    positions.add(Math.floor(idx));
    positions.add(Math.ceil(idx));
  }
  const indices = Array.from(positions).sort(compare);
  multiselect(arr, indices, 0, indices.length - 1, 0, arr.length - 1);
}
function multiselect(arr, indices, lo, hi, left, right) {
  if (lo > hi) return;
  const mid = lo + hi >> 1;
  quickselect(arr, indices[mid], left, right);
  multiselect(arr, indices, lo, mid - 1, left, indices[mid] - 1);
  multiselect(arr, indices, mid + 1, hi, indices[mid] + 1, right);
}
function compare(a, b2) {
  return a - b2;
}
function quantileIndex(len, p2) {
  const idx = (len - 1) * p2;
  if (p2 === 1) {
    return len - 1;
  } else if (p2 === 0) {
    return 0;
  } else if (idx % 1 !== 0) {
    return idx;
  } else {
    return idx;
  }
}
function median(x2) {
  return +quantile(x2, 0.5);
}
var g2 = 607 / 128;
var LOGSQRT2PI = Math.log(Math.sqrt(2 * Math.PI));
var SQRT_2PI$1 = Math.sqrt(2 * Math.PI);
function cumulativeDistribution(z) {
  let sum2 = z;
  let tmp = z;
  for (let i = 1; i < 30; i++) {
    tmp *= z * z / (2 * i + 1);
    sum2 += tmp;
  }
  return Math.round((0.5 + sum2 / SQRT_2PI$1 * Math.exp(-z * z / 2)) * 1e4) / 1e4;
}
var standardNormalTable = [];
for (let z = 0; z <= 3.09; z += 0.01) {
  standardNormalTable.push(cumulativeDistribution(z));
}
var TWO_OVER_SQRT_PI = 2 / Math.sqrt(Math.PI);
var SQRT_2PI = Math.sqrt(2 * Math.PI);

// deps/decimal.js/pkg/decimal.mjs
/*!
 *  decimal.js v10.6.0
 *  An arbitrary-precision Decimal type for JavaScript.
 *  https://github.com/MikeMcl/decimal.js
 *  Copyright (c) 2025 Michael Mclaughlin <M8ch88l@gmail.com>
 *  MIT Licence
 */
var EXP_LIMIT = 9e15;
var MAX_DIGITS = 1e9;
var NUMERALS = "0123456789abcdef";
var LN10 = "2.3025850929940456840179914546843642076011014886287729760333279009675726096773524802359972050895982983419677840422862486334095254650828067566662873690987816894829072083255546808437998948262331985283935053089653777326288461633662222876982198867465436674744042432743651550489343149393914796194044002221051017141748003688084012647080685567743216228355220114804663715659121373450747856947683463616792101806445070648000277502684916746550586856935673420670581136429224554405758925724208241314695689016758940256776311356919292033376587141660230105703089634572075440370847469940168269282808481184289314848524948644871927809676271275775397027668605952496716674183485704422507197965004714951050492214776567636938662976979522110718264549734772662425709429322582798502585509785265383207606726317164309505995087807523710333101197857547331541421808427543863591778117054309827482385045648019095610299291824318237525357709750539565187697510374970888692180205189339507238539205144634197265287286965110862571492198849978748873771345686209167058";
var PI = "3.1415926535897932384626433832795028841971693993751058209749445923078164062862089986280348253421170679821480865132823066470938446095505822317253594081284811174502841027019385211055596446229489549303819644288109756659334461284756482337867831652712019091456485669234603486104543266482133936072602491412737245870066063155881748815209209628292540917153643678925903600113305305488204665213841469519415116094330572703657595919530921861173819326117931051185480744623799627495673518857527248912279381830119491298336733624406566430860213949463952247371907021798609437027705392171762931767523846748184676694051320005681271452635608277857713427577896091736371787214684409012249534301465495853710507922796892589235420199561121290219608640344181598136297747713099605187072113499999983729780499510597317328160963185950244594553469083026425223082533446850352619311881710100031378387528865875332083814206171776691473035982534904287554687311595628638823537875937519577818577805321712268066130019278766111959092164201989380952572010654858632789";
var DEFAULTS = {
  // These values must be integers within the stated ranges (inclusive).
  // Most of these values can be changed at run-time using the `Decimal.config` method.
  // The maximum number of significant digits of the result of a calculation or base conversion.
  // E.g. `Decimal.config({ precision: 20 });`
  precision: 20,
  // 1 to MAX_DIGITS
  // The rounding mode used when rounding to `precision`.
  //
  // ROUND_UP         0 Away from zero.
  // ROUND_DOWN       1 Towards zero.
  // ROUND_CEIL       2 Towards +Infinity.
  // ROUND_FLOOR      3 Towards -Infinity.
  // ROUND_HALF_UP    4 Towards nearest neighbour. If equidistant, up.
  // ROUND_HALF_DOWN  5 Towards nearest neighbour. If equidistant, down.
  // ROUND_HALF_EVEN  6 Towards nearest neighbour. If equidistant, towards even neighbour.
  // ROUND_HALF_CEIL  7 Towards nearest neighbour. If equidistant, towards +Infinity.
  // ROUND_HALF_FLOOR 8 Towards nearest neighbour. If equidistant, towards -Infinity.
  //
  // E.g.
  // `Decimal.rounding = 4;`
  // `Decimal.rounding = Decimal.ROUND_HALF_UP;`
  rounding: 4,
  // 0 to 8
  // The modulo mode used when calculating the modulus: a mod n.
  // The quotient (q = a / n) is calculated according to the corresponding rounding mode.
  // The remainder (r) is calculated as: r = a - n * q.
  //
  // UP         0 The remainder is positive if the dividend is negative, else is negative.
  // DOWN       1 The remainder has the same sign as the dividend (JavaScript %).
  // FLOOR      3 The remainder has the same sign as the divisor (Python %).
  // HALF_EVEN  6 The IEEE 754 remainder function.
  // EUCLID     9 Euclidian division. q = sign(n) * floor(a / abs(n)). Always positive.
  //
  // Truncated division (1), floored division (3), the IEEE 754 remainder (6), and Euclidian
  // division (9) are commonly used for the modulus operation. The other rounding modes can also
  // be used, but they may not give useful results.
  modulo: 1,
  // 0 to 9
  // The exponent value at and beneath which `toString` returns exponential notation.
  // JavaScript numbers: -7
  toExpNeg: -7,
  // 0 to -EXP_LIMIT
  // The exponent value at and above which `toString` returns exponential notation.
  // JavaScript numbers: 21
  toExpPos: 21,
  // 0 to EXP_LIMIT
  // The minimum exponent value, beneath which underflow to zero occurs.
  // JavaScript numbers: -324  (5e-324)
  minE: -EXP_LIMIT,
  // -1 to -EXP_LIMIT
  // The maximum exponent value, above which overflow to Infinity occurs.
  // JavaScript numbers: 308  (1.7976931348623157e+308)
  maxE: EXP_LIMIT,
  // 1 to EXP_LIMIT
  // Whether to use cryptographically-secure random number generation, if available.
  crypto: false
  // true/false
};
var inexact;
var quadrant;
var external = true;
var decimalError = "[DecimalError] ";
var invalidArgument = decimalError + "Invalid argument: ";
var precisionLimitExceeded = decimalError + "Precision limit exceeded";
var cryptoUnavailable = decimalError + "crypto unavailable";
var tag = "[object Decimal]";
var mathfloor = Math.floor;
var mathpow = Math.pow;
var isBinary = /^0b([01]+(\.[01]*)?|\.[01]+)(p[+-]?\d+)?$/i;
var isHex = /^0x([0-9a-f]+(\.[0-9a-f]*)?|\.[0-9a-f]+)(p[+-]?\d+)?$/i;
var isOctal = /^0o([0-7]+(\.[0-7]*)?|\.[0-7]+)(p[+-]?\d+)?$/i;
var isDecimal = /^(\d+(\.\d*)?|\.\d+)(e[+-]?\d+)?$/i;
var BASE = 1e7;
var LOG_BASE = 7;
var MAX_SAFE_INTEGER = 9007199254740991;
var LN10_PRECISION = LN10.length - 1;
var PI_PRECISION = PI.length - 1;
var P = { toStringTag: tag };
P.absoluteValue = P.abs = function() {
  var x2 = new this.constructor(this);
  if (x2.s < 0) x2.s = 1;
  return finalise(x2);
};
P.ceil = function() {
  return finalise(new this.constructor(this), this.e + 1, 2);
};
P.clampedTo = P.clamp = function(min2, max2) {
  var k2, x2 = this, Ctor = x2.constructor;
  min2 = new Ctor(min2);
  max2 = new Ctor(max2);
  if (!min2.s || !max2.s) return new Ctor(NaN);
  if (min2.gt(max2)) throw Error(invalidArgument + max2);
  k2 = x2.cmp(min2);
  return k2 < 0 ? min2 : x2.cmp(max2) > 0 ? max2 : new Ctor(x2);
};
P.comparedTo = P.cmp = function(y) {
  var i, j2, xdL, ydL, x2 = this, xd = x2.d, yd = (y = new x2.constructor(y)).d, xs = x2.s, ys = y.s;
  if (!xd || !yd) {
    return !xs || !ys ? NaN : xs !== ys ? xs : xd === yd ? 0 : !xd ^ xs < 0 ? 1 : -1;
  }
  if (!xd[0] || !yd[0]) return xd[0] ? xs : yd[0] ? -ys : 0;
  if (xs !== ys) return xs;
  if (x2.e !== y.e) return x2.e > y.e ^ xs < 0 ? 1 : -1;
  xdL = xd.length;
  ydL = yd.length;
  for (i = 0, j2 = xdL < ydL ? xdL : ydL; i < j2; ++i) {
    if (xd[i] !== yd[i]) return xd[i] > yd[i] ^ xs < 0 ? 1 : -1;
  }
  return xdL === ydL ? 0 : xdL > ydL ^ xs < 0 ? 1 : -1;
};
P.cosine = P.cos = function() {
  var pr, rm, x2 = this, Ctor = x2.constructor;
  if (!x2.d) return new Ctor(NaN);
  if (!x2.d[0]) return new Ctor(1);
  pr = Ctor.precision;
  rm = Ctor.rounding;
  Ctor.precision = pr + Math.max(x2.e, x2.sd()) + LOG_BASE;
  Ctor.rounding = 1;
  x2 = cosine(Ctor, toLessThanHalfPi(Ctor, x2));
  Ctor.precision = pr;
  Ctor.rounding = rm;
  return finalise(quadrant == 2 || quadrant == 3 ? x2.neg() : x2, pr, rm, true);
};
P.cubeRoot = P.cbrt = function() {
  var e, m, n, r, rep, s, sd, t, t3, t3plusx, x2 = this, Ctor = x2.constructor;
  if (!x2.isFinite() || x2.isZero()) return new Ctor(x2);
  external = false;
  s = x2.s * mathpow(x2.s * x2, 1 / 3);
  if (!s || Math.abs(s) == 1 / 0) {
    n = digitsToString(x2.d);
    e = x2.e;
    if (s = (e - n.length + 1) % 3) n += s == 1 || s == -2 ? "0" : "00";
    s = mathpow(n, 1 / 3);
    e = mathfloor((e + 1) / 3) - (e % 3 == (e < 0 ? -1 : 2));
    if (s == 1 / 0) {
      n = "5e" + e;
    } else {
      n = s.toExponential();
      n = n.slice(0, n.indexOf("e") + 1) + e;
    }
    r = new Ctor(n);
    r.s = x2.s;
  } else {
    r = new Ctor(s.toString());
  }
  sd = (e = Ctor.precision) + 3;
  for (; ; ) {
    t = r;
    t3 = t.times(t).times(t);
    t3plusx = t3.plus(x2);
    r = divide(t3plusx.plus(x2).times(t), t3plusx.plus(t3), sd + 2, 1);
    if (digitsToString(t.d).slice(0, sd) === (n = digitsToString(r.d)).slice(0, sd)) {
      n = n.slice(sd - 3, sd + 1);
      if (n == "9999" || !rep && n == "4999") {
        if (!rep) {
          finalise(t, e + 1, 0);
          if (t.times(t).times(t).eq(x2)) {
            r = t;
            break;
          }
        }
        sd += 4;
        rep = 1;
      } else {
        if (!+n || !+n.slice(1) && n.charAt(0) == "5") {
          finalise(r, e + 1, 1);
          m = !r.times(r).times(r).eq(x2);
        }
        break;
      }
    }
  }
  external = true;
  return finalise(r, e, Ctor.rounding, m);
};
P.decimalPlaces = P.dp = function() {
  var w2, d = this.d, n = NaN;
  if (d) {
    w2 = d.length - 1;
    n = (w2 - mathfloor(this.e / LOG_BASE)) * LOG_BASE;
    w2 = d[w2];
    if (w2) for (; w2 % 10 == 0; w2 /= 10) n--;
    if (n < 0) n = 0;
  }
  return n;
};
P.dividedBy = P.div = function(y) {
  return divide(this, new this.constructor(y));
};
P.dividedToIntegerBy = P.divToInt = function(y) {
  var x2 = this, Ctor = x2.constructor;
  return finalise(divide(x2, new Ctor(y), 0, 1, 1), Ctor.precision, Ctor.rounding);
};
P.equals = P.eq = function(y) {
  return this.cmp(y) === 0;
};
P.floor = function() {
  return finalise(new this.constructor(this), this.e + 1, 3);
};
P.greaterThan = P.gt = function(y) {
  return this.cmp(y) > 0;
};
P.greaterThanOrEqualTo = P.gte = function(y) {
  var k2 = this.cmp(y);
  return k2 == 1 || k2 === 0;
};
P.hyperbolicCosine = P.cosh = function() {
  var k2, n, pr, rm, len, x2 = this, Ctor = x2.constructor, one = new Ctor(1);
  if (!x2.isFinite()) return new Ctor(x2.s ? 1 / 0 : NaN);
  if (x2.isZero()) return one;
  pr = Ctor.precision;
  rm = Ctor.rounding;
  Ctor.precision = pr + Math.max(x2.e, x2.sd()) + 4;
  Ctor.rounding = 1;
  len = x2.d.length;
  if (len < 32) {
    k2 = Math.ceil(len / 3);
    n = (1 / tinyPow(4, k2)).toString();
  } else {
    k2 = 16;
    n = "2.3283064365386962890625e-10";
  }
  x2 = taylorSeries(Ctor, 1, x2.times(n), new Ctor(1), true);
  var cosh2_x, i = k2, d8 = new Ctor(8);
  for (; i--; ) {
    cosh2_x = x2.times(x2);
    x2 = one.minus(cosh2_x.times(d8.minus(cosh2_x.times(d8))));
  }
  return finalise(x2, Ctor.precision = pr, Ctor.rounding = rm, true);
};
P.hyperbolicSine = P.sinh = function() {
  var k2, pr, rm, len, x2 = this, Ctor = x2.constructor;
  if (!x2.isFinite() || x2.isZero()) return new Ctor(x2);
  pr = Ctor.precision;
  rm = Ctor.rounding;
  Ctor.precision = pr + Math.max(x2.e, x2.sd()) + 4;
  Ctor.rounding = 1;
  len = x2.d.length;
  if (len < 3) {
    x2 = taylorSeries(Ctor, 2, x2, x2, true);
  } else {
    k2 = 1.4 * Math.sqrt(len);
    k2 = k2 > 16 ? 16 : k2 | 0;
    x2 = x2.times(1 / tinyPow(5, k2));
    x2 = taylorSeries(Ctor, 2, x2, x2, true);
    var sinh2_x, d5 = new Ctor(5), d16 = new Ctor(16), d20 = new Ctor(20);
    for (; k2--; ) {
      sinh2_x = x2.times(x2);
      x2 = x2.times(d5.plus(sinh2_x.times(d16.times(sinh2_x).plus(d20))));
    }
  }
  Ctor.precision = pr;
  Ctor.rounding = rm;
  return finalise(x2, pr, rm, true);
};
P.hyperbolicTangent = P.tanh = function() {
  var pr, rm, x2 = this, Ctor = x2.constructor;
  if (!x2.isFinite()) return new Ctor(x2.s);
  if (x2.isZero()) return new Ctor(x2);
  pr = Ctor.precision;
  rm = Ctor.rounding;
  Ctor.precision = pr + 7;
  Ctor.rounding = 1;
  return divide(x2.sinh(), x2.cosh(), Ctor.precision = pr, Ctor.rounding = rm);
};
P.inverseCosine = P.acos = function() {
  var x2 = this, Ctor = x2.constructor, k2 = x2.abs().cmp(1), pr = Ctor.precision, rm = Ctor.rounding;
  if (k2 !== -1) {
    return k2 === 0 ? x2.isNeg() ? getPi(Ctor, pr, rm) : new Ctor(0) : new Ctor(NaN);
  }
  if (x2.isZero()) return getPi(Ctor, pr + 4, rm).times(0.5);
  Ctor.precision = pr + 6;
  Ctor.rounding = 1;
  x2 = new Ctor(1).minus(x2).div(x2.plus(1)).sqrt().atan();
  Ctor.precision = pr;
  Ctor.rounding = rm;
  return x2.times(2);
};
P.inverseHyperbolicCosine = P.acosh = function() {
  var pr, rm, x2 = this, Ctor = x2.constructor;
  if (x2.lte(1)) return new Ctor(x2.eq(1) ? 0 : NaN);
  if (!x2.isFinite()) return new Ctor(x2);
  pr = Ctor.precision;
  rm = Ctor.rounding;
  Ctor.precision = pr + Math.max(Math.abs(x2.e), x2.sd()) + 4;
  Ctor.rounding = 1;
  external = false;
  x2 = x2.times(x2).minus(1).sqrt().plus(x2);
  external = true;
  Ctor.precision = pr;
  Ctor.rounding = rm;
  return x2.ln();
};
P.inverseHyperbolicSine = P.asinh = function() {
  var pr, rm, x2 = this, Ctor = x2.constructor;
  if (!x2.isFinite() || x2.isZero()) return new Ctor(x2);
  pr = Ctor.precision;
  rm = Ctor.rounding;
  Ctor.precision = pr + 2 * Math.max(Math.abs(x2.e), x2.sd()) + 6;
  Ctor.rounding = 1;
  external = false;
  x2 = x2.times(x2).plus(1).sqrt().plus(x2);
  external = true;
  Ctor.precision = pr;
  Ctor.rounding = rm;
  return x2.ln();
};
P.inverseHyperbolicTangent = P.atanh = function() {
  var pr, rm, wpr, xsd, x2 = this, Ctor = x2.constructor;
  if (!x2.isFinite()) return new Ctor(NaN);
  if (x2.e >= 0) return new Ctor(x2.abs().eq(1) ? x2.s / 0 : x2.isZero() ? x2 : NaN);
  pr = Ctor.precision;
  rm = Ctor.rounding;
  xsd = x2.sd();
  if (Math.max(xsd, pr) < 2 * -x2.e - 1) return finalise(new Ctor(x2), pr, rm, true);
  Ctor.precision = wpr = xsd - x2.e;
  x2 = divide(x2.plus(1), new Ctor(1).minus(x2), wpr + pr, 1);
  Ctor.precision = pr + 4;
  Ctor.rounding = 1;
  x2 = x2.ln();
  Ctor.precision = pr;
  Ctor.rounding = rm;
  return x2.times(0.5);
};
P.inverseSine = P.asin = function() {
  var halfPi, k2, pr, rm, x2 = this, Ctor = x2.constructor;
  if (x2.isZero()) return new Ctor(x2);
  k2 = x2.abs().cmp(1);
  pr = Ctor.precision;
  rm = Ctor.rounding;
  if (k2 !== -1) {
    if (k2 === 0) {
      halfPi = getPi(Ctor, pr + 4, rm).times(0.5);
      halfPi.s = x2.s;
      return halfPi;
    }
    return new Ctor(NaN);
  }
  Ctor.precision = pr + 6;
  Ctor.rounding = 1;
  x2 = x2.div(new Ctor(1).minus(x2.times(x2)).sqrt().plus(1)).atan();
  Ctor.precision = pr;
  Ctor.rounding = rm;
  return x2.times(2);
};
P.inverseTangent = P.atan = function() {
  var i, j2, k2, n, px, t, r, wpr, x2, x3 = this, Ctor = x3.constructor, pr = Ctor.precision, rm = Ctor.rounding;
  if (!x3.isFinite()) {
    if (!x3.s) return new Ctor(NaN);
    if (pr + 4 <= PI_PRECISION) {
      r = getPi(Ctor, pr + 4, rm).times(0.5);
      r.s = x3.s;
      return r;
    }
  } else if (x3.isZero()) {
    return new Ctor(x3);
  } else if (x3.abs().eq(1) && pr + 4 <= PI_PRECISION) {
    r = getPi(Ctor, pr + 4, rm).times(0.25);
    r.s = x3.s;
    return r;
  }
  Ctor.precision = wpr = pr + 10;
  Ctor.rounding = 1;
  k2 = Math.min(28, wpr / LOG_BASE + 2 | 0);
  for (i = k2; i; --i) x3 = x3.div(x3.times(x3).plus(1).sqrt().plus(1));
  external = false;
  j2 = Math.ceil(wpr / LOG_BASE);
  n = 1;
  x2 = x3.times(x3);
  r = new Ctor(x3);
  px = x3;
  for (; i !== -1; ) {
    px = px.times(x2);
    t = r.minus(px.div(n += 2));
    px = px.times(x2);
    r = t.plus(px.div(n += 2));
    if (r.d[j2] !== void 0) for (i = j2; r.d[i] === t.d[i] && i--; ) ;
  }
  if (k2) r = r.times(2 << k2 - 1);
  external = true;
  return finalise(r, Ctor.precision = pr, Ctor.rounding = rm, true);
};
P.isFinite = function() {
  return !!this.d;
};
P.isInteger = P.isInt = function() {
  return !!this.d && mathfloor(this.e / LOG_BASE) > this.d.length - 2;
};
P.isNaN = function() {
  return !this.s;
};
P.isNegative = P.isNeg = function() {
  return this.s < 0;
};
P.isPositive = P.isPos = function() {
  return this.s > 0;
};
P.isZero = function() {
  return !!this.d && this.d[0] === 0;
};
P.lessThan = P.lt = function(y) {
  return this.cmp(y) < 0;
};
P.lessThanOrEqualTo = P.lte = function(y) {
  return this.cmp(y) < 1;
};
P.logarithm = P.log = function(base) {
  var isBase10, d, denominator, k2, inf, num, sd, r, arg = this, Ctor = arg.constructor, pr = Ctor.precision, rm = Ctor.rounding, guard = 5;
  if (base == null) {
    base = new Ctor(10);
    isBase10 = true;
  } else {
    base = new Ctor(base);
    d = base.d;
    if (base.s < 0 || !d || !d[0] || base.eq(1)) return new Ctor(NaN);
    isBase10 = base.eq(10);
  }
  d = arg.d;
  if (arg.s < 0 || !d || !d[0] || arg.eq(1)) {
    return new Ctor(d && !d[0] ? -1 / 0 : arg.s != 1 ? NaN : d ? 0 : 1 / 0);
  }
  if (isBase10) {
    if (d.length > 1) {
      inf = true;
    } else {
      for (k2 = d[0]; k2 % 10 === 0; ) k2 /= 10;
      inf = k2 !== 1;
    }
  }
  external = false;
  sd = pr + guard;
  num = naturalLogarithm(arg, sd);
  denominator = isBase10 ? getLn10(Ctor, sd + 10) : naturalLogarithm(base, sd);
  r = divide(num, denominator, sd, 1);
  if (checkRoundingDigits(r.d, k2 = pr, rm)) {
    do {
      sd += 10;
      num = naturalLogarithm(arg, sd);
      denominator = isBase10 ? getLn10(Ctor, sd + 10) : naturalLogarithm(base, sd);
      r = divide(num, denominator, sd, 1);
      if (!inf) {
        if (+digitsToString(r.d).slice(k2 + 1, k2 + 15) + 1 == 1e14) {
          r = finalise(r, pr + 1, 0);
        }
        break;
      }
    } while (checkRoundingDigits(r.d, k2 += 10, rm));
  }
  external = true;
  return finalise(r, pr, rm);
};
P.minus = P.sub = function(y) {
  var d, e, i, j2, k2, len, pr, rm, xd, xe2, xLTy, yd, x2 = this, Ctor = x2.constructor;
  y = new Ctor(y);
  if (!x2.d || !y.d) {
    if (!x2.s || !y.s) y = new Ctor(NaN);
    else if (x2.d) y.s = -y.s;
    else y = new Ctor(y.d || x2.s !== y.s ? x2 : NaN);
    return y;
  }
  if (x2.s != y.s) {
    y.s = -y.s;
    return x2.plus(y);
  }
  xd = x2.d;
  yd = y.d;
  pr = Ctor.precision;
  rm = Ctor.rounding;
  if (!xd[0] || !yd[0]) {
    if (yd[0]) y.s = -y.s;
    else if (xd[0]) y = new Ctor(x2);
    else return new Ctor(rm === 3 ? -0 : 0);
    return external ? finalise(y, pr, rm) : y;
  }
  e = mathfloor(y.e / LOG_BASE);
  xe2 = mathfloor(x2.e / LOG_BASE);
  xd = xd.slice();
  k2 = xe2 - e;
  if (k2) {
    xLTy = k2 < 0;
    if (xLTy) {
      d = xd;
      k2 = -k2;
      len = yd.length;
    } else {
      d = yd;
      e = xe2;
      len = xd.length;
    }
    i = Math.max(Math.ceil(pr / LOG_BASE), len) + 2;
    if (k2 > i) {
      k2 = i;
      d.length = 1;
    }
    d.reverse();
    for (i = k2; i--; ) d.push(0);
    d.reverse();
  } else {
    i = xd.length;
    len = yd.length;
    xLTy = i < len;
    if (xLTy) len = i;
    for (i = 0; i < len; i++) {
      if (xd[i] != yd[i]) {
        xLTy = xd[i] < yd[i];
        break;
      }
    }
    k2 = 0;
  }
  if (xLTy) {
    d = xd;
    xd = yd;
    yd = d;
    y.s = -y.s;
  }
  len = xd.length;
  for (i = yd.length - len; i > 0; --i) xd[len++] = 0;
  for (i = yd.length; i > k2; ) {
    if (xd[--i] < yd[i]) {
      for (j2 = i; j2 && xd[--j2] === 0; ) xd[j2] = BASE - 1;
      --xd[j2];
      xd[i] += BASE;
    }
    xd[i] -= yd[i];
  }
  for (; xd[--len] === 0; ) xd.pop();
  for (; xd[0] === 0; xd.shift()) --e;
  if (!xd[0]) return new Ctor(rm === 3 ? -0 : 0);
  y.d = xd;
  y.e = getBase10Exponent(xd, e);
  return external ? finalise(y, pr, rm) : y;
};
P.modulo = P.mod = function(y) {
  var q, x2 = this, Ctor = x2.constructor;
  y = new Ctor(y);
  if (!x2.d || !y.s || y.d && !y.d[0]) return new Ctor(NaN);
  if (!y.d || x2.d && !x2.d[0]) {
    return finalise(new Ctor(x2), Ctor.precision, Ctor.rounding);
  }
  external = false;
  if (Ctor.modulo == 9) {
    q = divide(x2, y.abs(), 0, 3, 1);
    q.s *= y.s;
  } else {
    q = divide(x2, y, 0, Ctor.modulo, 1);
  }
  q = q.times(y);
  external = true;
  return x2.minus(q);
};
P.naturalExponential = P.exp = function() {
  return naturalExponential(this);
};
P.naturalLogarithm = P.ln = function() {
  return naturalLogarithm(this);
};
P.negated = P.neg = function() {
  var x2 = new this.constructor(this);
  x2.s = -x2.s;
  return finalise(x2);
};
P.plus = P.add = function(y) {
  var carry, d, e, i, k2, len, pr, rm, xd, yd, x2 = this, Ctor = x2.constructor;
  y = new Ctor(y);
  if (!x2.d || !y.d) {
    if (!x2.s || !y.s) y = new Ctor(NaN);
    else if (!x2.d) y = new Ctor(y.d || x2.s === y.s ? x2 : NaN);
    return y;
  }
  if (x2.s != y.s) {
    y.s = -y.s;
    return x2.minus(y);
  }
  xd = x2.d;
  yd = y.d;
  pr = Ctor.precision;
  rm = Ctor.rounding;
  if (!xd[0] || !yd[0]) {
    if (!yd[0]) y = new Ctor(x2);
    return external ? finalise(y, pr, rm) : y;
  }
  k2 = mathfloor(x2.e / LOG_BASE);
  e = mathfloor(y.e / LOG_BASE);
  xd = xd.slice();
  i = k2 - e;
  if (i) {
    if (i < 0) {
      d = xd;
      i = -i;
      len = yd.length;
    } else {
      d = yd;
      e = k2;
      len = xd.length;
    }
    k2 = Math.ceil(pr / LOG_BASE);
    len = k2 > len ? k2 + 1 : len + 1;
    if (i > len) {
      i = len;
      d.length = 1;
    }
    d.reverse();
    for (; i--; ) d.push(0);
    d.reverse();
  }
  len = xd.length;
  i = yd.length;
  if (len - i < 0) {
    i = len;
    d = yd;
    yd = xd;
    xd = d;
  }
  for (carry = 0; i; ) {
    carry = (xd[--i] = xd[i] + yd[i] + carry) / BASE | 0;
    xd[i] %= BASE;
  }
  if (carry) {
    xd.unshift(carry);
    ++e;
  }
  for (len = xd.length; xd[--len] == 0; ) xd.pop();
  y.d = xd;
  y.e = getBase10Exponent(xd, e);
  return external ? finalise(y, pr, rm) : y;
};
P.precision = P.sd = function(z) {
  var k2, x2 = this;
  if (z !== void 0 && z !== !!z && z !== 1 && z !== 0) throw Error(invalidArgument + z);
  if (x2.d) {
    k2 = getPrecision(x2.d);
    if (z && x2.e + 1 > k2) k2 = x2.e + 1;
  } else {
    k2 = NaN;
  }
  return k2;
};
P.round = function() {
  var x2 = this, Ctor = x2.constructor;
  return finalise(new Ctor(x2), x2.e + 1, Ctor.rounding);
};
P.sine = P.sin = function() {
  var pr, rm, x2 = this, Ctor = x2.constructor;
  if (!x2.isFinite()) return new Ctor(NaN);
  if (x2.isZero()) return new Ctor(x2);
  pr = Ctor.precision;
  rm = Ctor.rounding;
  Ctor.precision = pr + Math.max(x2.e, x2.sd()) + LOG_BASE;
  Ctor.rounding = 1;
  x2 = sine(Ctor, toLessThanHalfPi(Ctor, x2));
  Ctor.precision = pr;
  Ctor.rounding = rm;
  return finalise(quadrant > 2 ? x2.neg() : x2, pr, rm, true);
};
P.squareRoot = P.sqrt = function() {
  var m, n, sd, r, rep, t, x2 = this, d = x2.d, e = x2.e, s = x2.s, Ctor = x2.constructor;
  if (s !== 1 || !d || !d[0]) {
    return new Ctor(!s || s < 0 && (!d || d[0]) ? NaN : d ? x2 : 1 / 0);
  }
  external = false;
  s = Math.sqrt(+x2);
  if (s == 0 || s == 1 / 0) {
    n = digitsToString(d);
    if ((n.length + e) % 2 == 0) n += "0";
    s = Math.sqrt(n);
    e = mathfloor((e + 1) / 2) - (e < 0 || e % 2);
    if (s == 1 / 0) {
      n = "5e" + e;
    } else {
      n = s.toExponential();
      n = n.slice(0, n.indexOf("e") + 1) + e;
    }
    r = new Ctor(n);
  } else {
    r = new Ctor(s.toString());
  }
  sd = (e = Ctor.precision) + 3;
  for (; ; ) {
    t = r;
    r = t.plus(divide(x2, t, sd + 2, 1)).times(0.5);
    if (digitsToString(t.d).slice(0, sd) === (n = digitsToString(r.d)).slice(0, sd)) {
      n = n.slice(sd - 3, sd + 1);
      if (n == "9999" || !rep && n == "4999") {
        if (!rep) {
          finalise(t, e + 1, 0);
          if (t.times(t).eq(x2)) {
            r = t;
            break;
          }
        }
        sd += 4;
        rep = 1;
      } else {
        if (!+n || !+n.slice(1) && n.charAt(0) == "5") {
          finalise(r, e + 1, 1);
          m = !r.times(r).eq(x2);
        }
        break;
      }
    }
  }
  external = true;
  return finalise(r, e, Ctor.rounding, m);
};
P.tangent = P.tan = function() {
  var pr, rm, x2 = this, Ctor = x2.constructor;
  if (!x2.isFinite()) return new Ctor(NaN);
  if (x2.isZero()) return new Ctor(x2);
  pr = Ctor.precision;
  rm = Ctor.rounding;
  Ctor.precision = pr + 10;
  Ctor.rounding = 1;
  x2 = x2.sin();
  x2.s = 1;
  x2 = divide(x2, new Ctor(1).minus(x2.times(x2)).sqrt(), pr + 10, 0);
  Ctor.precision = pr;
  Ctor.rounding = rm;
  return finalise(quadrant == 2 || quadrant == 4 ? x2.neg() : x2, pr, rm, true);
};
P.times = P.mul = function(y) {
  var carry, e, i, k2, r, rL, t, xdL, ydL, x2 = this, Ctor = x2.constructor, xd = x2.d, yd = (y = new Ctor(y)).d;
  y.s *= x2.s;
  if (!xd || !xd[0] || !yd || !yd[0]) {
    return new Ctor(!y.s || xd && !xd[0] && !yd || yd && !yd[0] && !xd ? NaN : !xd || !yd ? y.s / 0 : y.s * 0);
  }
  e = mathfloor(x2.e / LOG_BASE) + mathfloor(y.e / LOG_BASE);
  xdL = xd.length;
  ydL = yd.length;
  if (xdL < ydL) {
    r = xd;
    xd = yd;
    yd = r;
    rL = xdL;
    xdL = ydL;
    ydL = rL;
  }
  r = [];
  rL = xdL + ydL;
  for (i = rL; i--; ) r.push(0);
  for (i = ydL; --i >= 0; ) {
    carry = 0;
    for (k2 = xdL + i; k2 > i; ) {
      t = r[k2] + yd[i] * xd[k2 - i - 1] + carry;
      r[k2--] = t % BASE | 0;
      carry = t / BASE | 0;
    }
    r[k2] = (r[k2] + carry) % BASE | 0;
  }
  for (; !r[--rL]; ) r.pop();
  if (carry) ++e;
  else r.shift();
  y.d = r;
  y.e = getBase10Exponent(r, e);
  return external ? finalise(y, Ctor.precision, Ctor.rounding) : y;
};
P.toBinary = function(sd, rm) {
  return toStringBinary(this, 2, sd, rm);
};
P.toDecimalPlaces = P.toDP = function(dp, rm) {
  var x2 = this, Ctor = x2.constructor;
  x2 = new Ctor(x2);
  if (dp === void 0) return x2;
  checkInt32(dp, 0, MAX_DIGITS);
  if (rm === void 0) rm = Ctor.rounding;
  else checkInt32(rm, 0, 8);
  return finalise(x2, dp + x2.e + 1, rm);
};
P.toExponential = function(dp, rm) {
  var str, x2 = this, Ctor = x2.constructor;
  if (dp === void 0) {
    str = finiteToString(x2, true);
  } else {
    checkInt32(dp, 0, MAX_DIGITS);
    if (rm === void 0) rm = Ctor.rounding;
    else checkInt32(rm, 0, 8);
    x2 = finalise(new Ctor(x2), dp + 1, rm);
    str = finiteToString(x2, true, dp + 1);
  }
  return x2.isNeg() && !x2.isZero() ? "-" + str : str;
};
P.toFixed = function(dp, rm) {
  var str, y, x2 = this, Ctor = x2.constructor;
  if (dp === void 0) {
    str = finiteToString(x2);
  } else {
    checkInt32(dp, 0, MAX_DIGITS);
    if (rm === void 0) rm = Ctor.rounding;
    else checkInt32(rm, 0, 8);
    y = finalise(new Ctor(x2), dp + x2.e + 1, rm);
    str = finiteToString(y, false, dp + y.e + 1);
  }
  return x2.isNeg() && !x2.isZero() ? "-" + str : str;
};
P.toFraction = function(maxD) {
  var d, d0, d1, d2, e, k2, n, n0, n1, pr, q, r, x2 = this, xd = x2.d, Ctor = x2.constructor;
  if (!xd) return new Ctor(x2);
  n1 = d0 = new Ctor(1);
  d1 = n0 = new Ctor(0);
  d = new Ctor(d1);
  e = d.e = getPrecision(xd) - x2.e - 1;
  k2 = e % LOG_BASE;
  d.d[0] = mathpow(10, k2 < 0 ? LOG_BASE + k2 : k2);
  if (maxD == null) {
    maxD = e > 0 ? d : n1;
  } else {
    n = new Ctor(maxD);
    if (!n.isInt() || n.lt(n1)) throw Error(invalidArgument + n);
    maxD = n.gt(d) ? e > 0 ? d : n1 : n;
  }
  external = false;
  n = new Ctor(digitsToString(xd));
  pr = Ctor.precision;
  Ctor.precision = e = xd.length * LOG_BASE * 2;
  for (; ; ) {
    q = divide(n, d, 0, 1, 1);
    d2 = d0.plus(q.times(d1));
    if (d2.cmp(maxD) == 1) break;
    d0 = d1;
    d1 = d2;
    d2 = n1;
    n1 = n0.plus(q.times(d2));
    n0 = d2;
    d2 = d;
    d = n.minus(q.times(d2));
    n = d2;
  }
  d2 = divide(maxD.minus(d0), d1, 0, 1, 1);
  n0 = n0.plus(d2.times(n1));
  d0 = d0.plus(d2.times(d1));
  n0.s = n1.s = x2.s;
  r = divide(n1, d1, e, 1).minus(x2).abs().cmp(divide(n0, d0, e, 1).minus(x2).abs()) < 1 ? [n1, d1] : [n0, d0];
  Ctor.precision = pr;
  external = true;
  return r;
};
P.toHexadecimal = P.toHex = function(sd, rm) {
  return toStringBinary(this, 16, sd, rm);
};
P.toNearest = function(y, rm) {
  var x2 = this, Ctor = x2.constructor;
  x2 = new Ctor(x2);
  if (y == null) {
    if (!x2.d) return x2;
    y = new Ctor(1);
    rm = Ctor.rounding;
  } else {
    y = new Ctor(y);
    if (rm === void 0) {
      rm = Ctor.rounding;
    } else {
      checkInt32(rm, 0, 8);
    }
    if (!x2.d) return y.s ? x2 : y;
    if (!y.d) {
      if (y.s) y.s = x2.s;
      return y;
    }
  }
  if (y.d[0]) {
    external = false;
    x2 = divide(x2, y, 0, rm, 1).times(y);
    external = true;
    finalise(x2);
  } else {
    y.s = x2.s;
    x2 = y;
  }
  return x2;
};
P.toNumber = function() {
  return +this;
};
P.toOctal = function(sd, rm) {
  return toStringBinary(this, 8, sd, rm);
};
P.toPower = P.pow = function(y) {
  var e, k2, pr, r, rm, s, x2 = this, Ctor = x2.constructor, yn2 = +(y = new Ctor(y));
  if (!x2.d || !y.d || !x2.d[0] || !y.d[0]) return new Ctor(mathpow(+x2, yn2));
  x2 = new Ctor(x2);
  if (x2.eq(1)) return x2;
  pr = Ctor.precision;
  rm = Ctor.rounding;
  if (y.eq(1)) return finalise(x2, pr, rm);
  e = mathfloor(y.e / LOG_BASE);
  if (e >= y.d.length - 1 && (k2 = yn2 < 0 ? -yn2 : yn2) <= MAX_SAFE_INTEGER) {
    r = intPow(Ctor, x2, k2, pr);
    return y.s < 0 ? new Ctor(1).div(r) : finalise(r, pr, rm);
  }
  s = x2.s;
  if (s < 0) {
    if (e < y.d.length - 1) return new Ctor(NaN);
    if ((y.d[e] & 1) == 0) s = 1;
    if (x2.e == 0 && x2.d[0] == 1 && x2.d.length == 1) {
      x2.s = s;
      return x2;
    }
  }
  k2 = mathpow(+x2, yn2);
  e = k2 == 0 || !isFinite(k2) ? mathfloor(yn2 * (Math.log("0." + digitsToString(x2.d)) / Math.LN10 + x2.e + 1)) : new Ctor(k2 + "").e;
  if (e > Ctor.maxE + 1 || e < Ctor.minE - 1) return new Ctor(e > 0 ? s / 0 : 0);
  external = false;
  Ctor.rounding = x2.s = 1;
  k2 = Math.min(12, (e + "").length);
  r = naturalExponential(y.times(naturalLogarithm(x2, pr + k2)), pr);
  if (r.d) {
    r = finalise(r, pr + 5, 1);
    if (checkRoundingDigits(r.d, pr, rm)) {
      e = pr + 10;
      r = finalise(naturalExponential(y.times(naturalLogarithm(x2, e + k2)), e), e + 5, 1);
      if (+digitsToString(r.d).slice(pr + 1, pr + 15) + 1 == 1e14) {
        r = finalise(r, pr + 1, 0);
      }
    }
  }
  r.s = s;
  external = true;
  Ctor.rounding = rm;
  return finalise(r, pr, rm);
};
P.toPrecision = function(sd, rm) {
  var str, x2 = this, Ctor = x2.constructor;
  if (sd === void 0) {
    str = finiteToString(x2, x2.e <= Ctor.toExpNeg || x2.e >= Ctor.toExpPos);
  } else {
    checkInt32(sd, 1, MAX_DIGITS);
    if (rm === void 0) rm = Ctor.rounding;
    else checkInt32(rm, 0, 8);
    x2 = finalise(new Ctor(x2), sd, rm);
    str = finiteToString(x2, sd <= x2.e || x2.e <= Ctor.toExpNeg, sd);
  }
  return x2.isNeg() && !x2.isZero() ? "-" + str : str;
};
P.toSignificantDigits = P.toSD = function(sd, rm) {
  var x2 = this, Ctor = x2.constructor;
  if (sd === void 0) {
    sd = Ctor.precision;
    rm = Ctor.rounding;
  } else {
    checkInt32(sd, 1, MAX_DIGITS);
    if (rm === void 0) rm = Ctor.rounding;
    else checkInt32(rm, 0, 8);
  }
  return finalise(new Ctor(x2), sd, rm);
};
P.toString = function() {
  var x2 = this, Ctor = x2.constructor, str = finiteToString(x2, x2.e <= Ctor.toExpNeg || x2.e >= Ctor.toExpPos);
  return x2.isNeg() && !x2.isZero() ? "-" + str : str;
};
P.truncated = P.trunc = function() {
  return finalise(new this.constructor(this), this.e + 1, 1);
};
P.valueOf = P.toJSON = function() {
  var x2 = this, Ctor = x2.constructor, str = finiteToString(x2, x2.e <= Ctor.toExpNeg || x2.e >= Ctor.toExpPos);
  return x2.isNeg() ? "-" + str : str;
};
function digitsToString(d) {
  var i, k2, ws, indexOfLastWord = d.length - 1, str = "", w2 = d[0];
  if (indexOfLastWord > 0) {
    str += w2;
    for (i = 1; i < indexOfLastWord; i++) {
      ws = d[i] + "";
      k2 = LOG_BASE - ws.length;
      if (k2) str += getZeroString(k2);
      str += ws;
    }
    w2 = d[i];
    ws = w2 + "";
    k2 = LOG_BASE - ws.length;
    if (k2) str += getZeroString(k2);
  } else if (w2 === 0) {
    return "0";
  }
  for (; w2 % 10 === 0; ) w2 /= 10;
  return str + w2;
}
function checkInt32(i, min2, max2) {
  if (i !== ~~i || i < min2 || i > max2) {
    throw Error(invalidArgument + i);
  }
}
function checkRoundingDigits(d, i, rm, repeating) {
  var di, k2, r, rd;
  for (k2 = d[0]; k2 >= 10; k2 /= 10) --i;
  if (--i < 0) {
    i += LOG_BASE;
    di = 0;
  } else {
    di = Math.ceil((i + 1) / LOG_BASE);
    i %= LOG_BASE;
  }
  k2 = mathpow(10, LOG_BASE - i);
  rd = d[di] % k2 | 0;
  if (repeating == null) {
    if (i < 3) {
      if (i == 0) rd = rd / 100 | 0;
      else if (i == 1) rd = rd / 10 | 0;
      r = rm < 4 && rd == 99999 || rm > 3 && rd == 49999 || rd == 5e4 || rd == 0;
    } else {
      r = (rm < 4 && rd + 1 == k2 || rm > 3 && rd + 1 == k2 / 2) && (d[di + 1] / k2 / 100 | 0) == mathpow(10, i - 2) - 1 || (rd == k2 / 2 || rd == 0) && (d[di + 1] / k2 / 100 | 0) == 0;
    }
  } else {
    if (i < 4) {
      if (i == 0) rd = rd / 1e3 | 0;
      else if (i == 1) rd = rd / 100 | 0;
      else if (i == 2) rd = rd / 10 | 0;
      r = (repeating || rm < 4) && rd == 9999 || !repeating && rm > 3 && rd == 4999;
    } else {
      r = ((repeating || rm < 4) && rd + 1 == k2 || !repeating && rm > 3 && rd + 1 == k2 / 2) && (d[di + 1] / k2 / 1e3 | 0) == mathpow(10, i - 3) - 1;
    }
  }
  return r;
}
function convertBase(str, baseIn, baseOut) {
  var j2, arr = [0], arrL, i = 0, strL = str.length;
  for (; i < strL; ) {
    for (arrL = arr.length; arrL--; ) arr[arrL] *= baseIn;
    arr[0] += NUMERALS.indexOf(str.charAt(i++));
    for (j2 = 0; j2 < arr.length; j2++) {
      if (arr[j2] > baseOut - 1) {
        if (arr[j2 + 1] === void 0) arr[j2 + 1] = 0;
        arr[j2 + 1] += arr[j2] / baseOut | 0;
        arr[j2] %= baseOut;
      }
    }
  }
  return arr.reverse();
}
function cosine(Ctor, x2) {
  var k2, len, y;
  if (x2.isZero()) return x2;
  len = x2.d.length;
  if (len < 32) {
    k2 = Math.ceil(len / 3);
    y = (1 / tinyPow(4, k2)).toString();
  } else {
    k2 = 16;
    y = "2.3283064365386962890625e-10";
  }
  Ctor.precision += k2;
  x2 = taylorSeries(Ctor, 1, x2.times(y), new Ctor(1));
  for (var i = k2; i--; ) {
    var cos2x = x2.times(x2);
    x2 = cos2x.times(cos2x).minus(cos2x).times(8).plus(1);
  }
  Ctor.precision -= k2;
  return x2;
}
var divide = /* @__PURE__ */ (function() {
  function multiplyInteger(x2, k2, base) {
    var temp, carry = 0, i = x2.length;
    for (x2 = x2.slice(); i--; ) {
      temp = x2[i] * k2 + carry;
      x2[i] = temp % base | 0;
      carry = temp / base | 0;
    }
    if (carry) x2.unshift(carry);
    return x2;
  }
  function compare2(a, b2, aL, bL) {
    var i, r;
    if (aL != bL) {
      r = aL > bL ? 1 : -1;
    } else {
      for (i = r = 0; i < aL; i++) {
        if (a[i] != b2[i]) {
          r = a[i] > b2[i] ? 1 : -1;
          break;
        }
      }
    }
    return r;
  }
  function subtract(a, b2, aL, base) {
    var i = 0;
    for (; aL--; ) {
      a[aL] -= i;
      i = a[aL] < b2[aL] ? 1 : 0;
      a[aL] = i * base + a[aL] - b2[aL];
    }
    for (; !a[0] && a.length > 1; ) a.shift();
  }
  return function(x2, y, pr, rm, dp, base) {
    var cmp, e, i, k2, logBase, more, prod, prodL, q, qd, rem, remL, rem0, sd, t, xi, xL, yd0, yL, yz, Ctor = x2.constructor, sign2 = x2.s == y.s ? 1 : -1, xd = x2.d, yd = y.d;
    if (!xd || !xd[0] || !yd || !yd[0]) {
      return new Ctor(
        // Return NaN if either NaN, or both Infinity or 0.
        !x2.s || !y.s || (xd ? yd && xd[0] == yd[0] : !yd) ? NaN : (
          // Return ±0 if x is 0 or y is ±Infinity, or return ±Infinity as y is 0.
          xd && xd[0] == 0 || !yd ? sign2 * 0 : sign2 / 0
        )
      );
    }
    if (base) {
      logBase = 1;
      e = x2.e - y.e;
    } else {
      base = BASE;
      logBase = LOG_BASE;
      e = mathfloor(x2.e / logBase) - mathfloor(y.e / logBase);
    }
    yL = yd.length;
    xL = xd.length;
    q = new Ctor(sign2);
    qd = q.d = [];
    for (i = 0; yd[i] == (xd[i] || 0); i++) ;
    if (yd[i] > (xd[i] || 0)) e--;
    if (pr == null) {
      sd = pr = Ctor.precision;
      rm = Ctor.rounding;
    } else if (dp) {
      sd = pr + (x2.e - y.e) + 1;
    } else {
      sd = pr;
    }
    if (sd < 0) {
      qd.push(1);
      more = true;
    } else {
      sd = sd / logBase + 2 | 0;
      i = 0;
      if (yL == 1) {
        k2 = 0;
        yd = yd[0];
        sd++;
        for (; (i < xL || k2) && sd--; i++) {
          t = k2 * base + (xd[i] || 0);
          qd[i] = t / yd | 0;
          k2 = t % yd | 0;
        }
        more = k2 || i < xL;
      } else {
        k2 = base / (yd[0] + 1) | 0;
        if (k2 > 1) {
          yd = multiplyInteger(yd, k2, base);
          xd = multiplyInteger(xd, k2, base);
          yL = yd.length;
          xL = xd.length;
        }
        xi = yL;
        rem = xd.slice(0, yL);
        remL = rem.length;
        for (; remL < yL; ) rem[remL++] = 0;
        yz = yd.slice();
        yz.unshift(0);
        yd0 = yd[0];
        if (yd[1] >= base / 2) ++yd0;
        do {
          k2 = 0;
          cmp = compare2(yd, rem, yL, remL);
          if (cmp < 0) {
            rem0 = rem[0];
            if (yL != remL) rem0 = rem0 * base + (rem[1] || 0);
            k2 = rem0 / yd0 | 0;
            if (k2 > 1) {
              if (k2 >= base) k2 = base - 1;
              prod = multiplyInteger(yd, k2, base);
              prodL = prod.length;
              remL = rem.length;
              cmp = compare2(prod, rem, prodL, remL);
              if (cmp == 1) {
                k2--;
                subtract(prod, yL < prodL ? yz : yd, prodL, base);
              }
            } else {
              if (k2 == 0) cmp = k2 = 1;
              prod = yd.slice();
            }
            prodL = prod.length;
            if (prodL < remL) prod.unshift(0);
            subtract(rem, prod, remL, base);
            if (cmp == -1) {
              remL = rem.length;
              cmp = compare2(yd, rem, yL, remL);
              if (cmp < 1) {
                k2++;
                subtract(rem, yL < remL ? yz : yd, remL, base);
              }
            }
            remL = rem.length;
          } else if (cmp === 0) {
            k2++;
            rem = [0];
          }
          qd[i++] = k2;
          if (cmp && rem[0]) {
            rem[remL++] = xd[xi] || 0;
          } else {
            rem = [xd[xi]];
            remL = 1;
          }
        } while ((xi++ < xL || rem[0] !== void 0) && sd--);
        more = rem[0] !== void 0;
      }
      if (!qd[0]) qd.shift();
    }
    if (logBase == 1) {
      q.e = e;
      inexact = more;
    } else {
      for (i = 1, k2 = qd[0]; k2 >= 10; k2 /= 10) i++;
      q.e = i + e * logBase - 1;
      finalise(q, dp ? pr + q.e + 1 : pr, rm, more);
    }
    return q;
  };
})();
function finalise(x2, sd, rm, isTruncated) {
  var digits, i, j2, k2, rd, roundUp, w2, xd, xdi, Ctor = x2.constructor;
  out: if (sd != null) {
    xd = x2.d;
    if (!xd) return x2;
    for (digits = 1, k2 = xd[0]; k2 >= 10; k2 /= 10) digits++;
    i = sd - digits;
    if (i < 0) {
      i += LOG_BASE;
      j2 = sd;
      w2 = xd[xdi = 0];
      rd = w2 / mathpow(10, digits - j2 - 1) % 10 | 0;
    } else {
      xdi = Math.ceil((i + 1) / LOG_BASE);
      k2 = xd.length;
      if (xdi >= k2) {
        if (isTruncated) {
          for (; k2++ <= xdi; ) xd.push(0);
          w2 = rd = 0;
          digits = 1;
          i %= LOG_BASE;
          j2 = i - LOG_BASE + 1;
        } else {
          break out;
        }
      } else {
        w2 = k2 = xd[xdi];
        for (digits = 1; k2 >= 10; k2 /= 10) digits++;
        i %= LOG_BASE;
        j2 = i - LOG_BASE + digits;
        rd = j2 < 0 ? 0 : w2 / mathpow(10, digits - j2 - 1) % 10 | 0;
      }
    }
    isTruncated = isTruncated || sd < 0 || xd[xdi + 1] !== void 0 || (j2 < 0 ? w2 : w2 % mathpow(10, digits - j2 - 1));
    roundUp = rm < 4 ? (rd || isTruncated) && (rm == 0 || rm == (x2.s < 0 ? 3 : 2)) : rd > 5 || rd == 5 && (rm == 4 || isTruncated || rm == 6 && // Check whether the digit to the left of the rounding digit is odd.
    (i > 0 ? j2 > 0 ? w2 / mathpow(10, digits - j2) : 0 : xd[xdi - 1]) % 10 & 1 || rm == (x2.s < 0 ? 8 : 7));
    if (sd < 1 || !xd[0]) {
      xd.length = 0;
      if (roundUp) {
        sd -= x2.e + 1;
        xd[0] = mathpow(10, (LOG_BASE - sd % LOG_BASE) % LOG_BASE);
        x2.e = -sd || 0;
      } else {
        xd[0] = x2.e = 0;
      }
      return x2;
    }
    if (i == 0) {
      xd.length = xdi;
      k2 = 1;
      xdi--;
    } else {
      xd.length = xdi + 1;
      k2 = mathpow(10, LOG_BASE - i);
      xd[xdi] = j2 > 0 ? (w2 / mathpow(10, digits - j2) % mathpow(10, j2) | 0) * k2 : 0;
    }
    if (roundUp) {
      for (; ; ) {
        if (xdi == 0) {
          for (i = 1, j2 = xd[0]; j2 >= 10; j2 /= 10) i++;
          j2 = xd[0] += k2;
          for (k2 = 1; j2 >= 10; j2 /= 10) k2++;
          if (i != k2) {
            x2.e++;
            if (xd[0] == BASE) xd[0] = 1;
          }
          break;
        } else {
          xd[xdi] += k2;
          if (xd[xdi] != BASE) break;
          xd[xdi--] = 0;
          k2 = 1;
        }
      }
    }
    for (i = xd.length; xd[--i] === 0; ) xd.pop();
  }
  if (external) {
    if (x2.e > Ctor.maxE) {
      x2.d = null;
      x2.e = NaN;
    } else if (x2.e < Ctor.minE) {
      x2.e = 0;
      x2.d = [0];
    }
  }
  return x2;
}
function finiteToString(x2, isExp, sd) {
  if (!x2.isFinite()) return nonFiniteToString(x2);
  var k2, e = x2.e, str = digitsToString(x2.d), len = str.length;
  if (isExp) {
    if (sd && (k2 = sd - len) > 0) {
      str = str.charAt(0) + "." + str.slice(1) + getZeroString(k2);
    } else if (len > 1) {
      str = str.charAt(0) + "." + str.slice(1);
    }
    str = str + (x2.e < 0 ? "e" : "e+") + x2.e;
  } else if (e < 0) {
    str = "0." + getZeroString(-e - 1) + str;
    if (sd && (k2 = sd - len) > 0) str += getZeroString(k2);
  } else if (e >= len) {
    str += getZeroString(e + 1 - len);
    if (sd && (k2 = sd - e - 1) > 0) str = str + "." + getZeroString(k2);
  } else {
    if ((k2 = e + 1) < len) str = str.slice(0, k2) + "." + str.slice(k2);
    if (sd && (k2 = sd - len) > 0) {
      if (e + 1 === len) str += ".";
      str += getZeroString(k2);
    }
  }
  return str;
}
function getBase10Exponent(digits, e) {
  var w2 = digits[0];
  for (e *= LOG_BASE; w2 >= 10; w2 /= 10) e++;
  return e;
}
function getLn10(Ctor, sd, pr) {
  if (sd > LN10_PRECISION) {
    external = true;
    if (pr) Ctor.precision = pr;
    throw Error(precisionLimitExceeded);
  }
  return finalise(new Ctor(LN10), sd, 1, true);
}
function getPi(Ctor, sd, rm) {
  if (sd > PI_PRECISION) throw Error(precisionLimitExceeded);
  return finalise(new Ctor(PI), sd, rm, true);
}
function getPrecision(digits) {
  var w2 = digits.length - 1, len = w2 * LOG_BASE + 1;
  w2 = digits[w2];
  if (w2) {
    for (; w2 % 10 == 0; w2 /= 10) len--;
    for (w2 = digits[0]; w2 >= 10; w2 /= 10) len++;
  }
  return len;
}
function getZeroString(k2) {
  var zs = "";
  for (; k2--; ) zs += "0";
  return zs;
}
function intPow(Ctor, x2, n, pr) {
  var isTruncated, r = new Ctor(1), k2 = Math.ceil(pr / LOG_BASE + 4);
  external = false;
  for (; ; ) {
    if (n % 2) {
      r = r.times(x2);
      if (truncate(r.d, k2)) isTruncated = true;
    }
    n = mathfloor(n / 2);
    if (n === 0) {
      n = r.d.length - 1;
      if (isTruncated && r.d[n] === 0) ++r.d[n];
      break;
    }
    x2 = x2.times(x2);
    truncate(x2.d, k2);
  }
  external = true;
  return r;
}
function isOdd(n) {
  return n.d[n.d.length - 1] & 1;
}
function maxOrMin(Ctor, args, n) {
  var k2, y, x2 = new Ctor(args[0]), i = 0;
  for (; ++i < args.length; ) {
    y = new Ctor(args[i]);
    if (!y.s) {
      x2 = y;
      break;
    }
    k2 = x2.cmp(y);
    if (k2 === n || k2 === 0 && x2.s === n) {
      x2 = y;
    }
  }
  return x2;
}
function naturalExponential(x2, sd) {
  var denominator, guard, j2, pow2, sum2, t, wpr, rep = 0, i = 0, k2 = 0, Ctor = x2.constructor, rm = Ctor.rounding, pr = Ctor.precision;
  if (!x2.d || !x2.d[0] || x2.e > 17) {
    return new Ctor(x2.d ? !x2.d[0] ? 1 : x2.s < 0 ? 0 : 1 / 0 : x2.s ? x2.s < 0 ? 0 : x2 : 0 / 0);
  }
  if (sd == null) {
    external = false;
    wpr = pr;
  } else {
    wpr = sd;
  }
  t = new Ctor(0.03125);
  while (x2.e > -2) {
    x2 = x2.times(t);
    k2 += 5;
  }
  guard = Math.log(mathpow(2, k2)) / Math.LN10 * 2 + 5 | 0;
  wpr += guard;
  denominator = pow2 = sum2 = new Ctor(1);
  Ctor.precision = wpr;
  for (; ; ) {
    pow2 = finalise(pow2.times(x2), wpr, 1);
    denominator = denominator.times(++i);
    t = sum2.plus(divide(pow2, denominator, wpr, 1));
    if (digitsToString(t.d).slice(0, wpr) === digitsToString(sum2.d).slice(0, wpr)) {
      j2 = k2;
      while (j2--) sum2 = finalise(sum2.times(sum2), wpr, 1);
      if (sd == null) {
        if (rep < 3 && checkRoundingDigits(sum2.d, wpr - guard, rm, rep)) {
          Ctor.precision = wpr += 10;
          denominator = pow2 = t = new Ctor(1);
          i = 0;
          rep++;
        } else {
          return finalise(sum2, Ctor.precision = pr, rm, external = true);
        }
      } else {
        Ctor.precision = pr;
        return sum2;
      }
    }
    sum2 = t;
  }
}
function naturalLogarithm(y, sd) {
  var c2, c0, denominator, e, numerator, rep, sum2, t, wpr, x1, x2, n = 1, guard = 10, x3 = y, xd = x3.d, Ctor = x3.constructor, rm = Ctor.rounding, pr = Ctor.precision;
  if (x3.s < 0 || !xd || !xd[0] || !x3.e && xd[0] == 1 && xd.length == 1) {
    return new Ctor(xd && !xd[0] ? -1 / 0 : x3.s != 1 ? NaN : xd ? 0 : x3);
  }
  if (sd == null) {
    external = false;
    wpr = pr;
  } else {
    wpr = sd;
  }
  Ctor.precision = wpr += guard;
  c2 = digitsToString(xd);
  c0 = c2.charAt(0);
  if (Math.abs(e = x3.e) < 15e14) {
    while (c0 < 7 && c0 != 1 || c0 == 1 && c2.charAt(1) > 3) {
      x3 = x3.times(y);
      c2 = digitsToString(x3.d);
      c0 = c2.charAt(0);
      n++;
    }
    e = x3.e;
    if (c0 > 1) {
      x3 = new Ctor("0." + c2);
      e++;
    } else {
      x3 = new Ctor(c0 + "." + c2.slice(1));
    }
  } else {
    t = getLn10(Ctor, wpr + 2, pr).times(e + "");
    x3 = naturalLogarithm(new Ctor(c0 + "." + c2.slice(1)), wpr - guard).plus(t);
    Ctor.precision = pr;
    return sd == null ? finalise(x3, pr, rm, external = true) : x3;
  }
  x1 = x3;
  sum2 = numerator = x3 = divide(x3.minus(1), x3.plus(1), wpr, 1);
  x2 = finalise(x3.times(x3), wpr, 1);
  denominator = 3;
  for (; ; ) {
    numerator = finalise(numerator.times(x2), wpr, 1);
    t = sum2.plus(divide(numerator, new Ctor(denominator), wpr, 1));
    if (digitsToString(t.d).slice(0, wpr) === digitsToString(sum2.d).slice(0, wpr)) {
      sum2 = sum2.times(2);
      if (e !== 0) sum2 = sum2.plus(getLn10(Ctor, wpr + 2, pr).times(e + ""));
      sum2 = divide(sum2, new Ctor(n), wpr, 1);
      if (sd == null) {
        if (checkRoundingDigits(sum2.d, wpr - guard, rm, rep)) {
          Ctor.precision = wpr += guard;
          t = numerator = x3 = divide(x1.minus(1), x1.plus(1), wpr, 1);
          x2 = finalise(x3.times(x3), wpr, 1);
          denominator = rep = 1;
        } else {
          return finalise(sum2, Ctor.precision = pr, rm, external = true);
        }
      } else {
        Ctor.precision = pr;
        return sum2;
      }
    }
    sum2 = t;
    denominator += 2;
  }
}
function nonFiniteToString(x2) {
  return String(x2.s * x2.s / 0);
}
function parseDecimal(x2, str) {
  var e, i, len;
  if ((e = str.indexOf(".")) > -1) str = str.replace(".", "");
  if ((i = str.search(/e/i)) > 0) {
    if (e < 0) e = i;
    e += +str.slice(i + 1);
    str = str.substring(0, i);
  } else if (e < 0) {
    e = str.length;
  }
  for (i = 0; str.charCodeAt(i) === 48; i++) ;
  for (len = str.length; str.charCodeAt(len - 1) === 48; --len) ;
  str = str.slice(i, len);
  if (str) {
    len -= i;
    x2.e = e = e - i - 1;
    x2.d = [];
    i = (e + 1) % LOG_BASE;
    if (e < 0) i += LOG_BASE;
    if (i < len) {
      if (i) x2.d.push(+str.slice(0, i));
      for (len -= LOG_BASE; i < len; ) x2.d.push(+str.slice(i, i += LOG_BASE));
      str = str.slice(i);
      i = LOG_BASE - str.length;
    } else {
      i -= len;
    }
    for (; i--; ) str += "0";
    x2.d.push(+str);
    if (external) {
      if (x2.e > x2.constructor.maxE) {
        x2.d = null;
        x2.e = NaN;
      } else if (x2.e < x2.constructor.minE) {
        x2.e = 0;
        x2.d = [0];
      }
    }
  } else {
    x2.e = 0;
    x2.d = [0];
  }
  return x2;
}
function parseOther(x2, str) {
  var base, Ctor, divisor, i, isFloat, len, p2, xd, xe2;
  if (str.indexOf("_") > -1) {
    str = str.replace(/(\d)_(?=\d)/g, "$1");
    if (isDecimal.test(str)) return parseDecimal(x2, str);
  } else if (str === "Infinity" || str === "NaN") {
    if (!+str) x2.s = NaN;
    x2.e = NaN;
    x2.d = null;
    return x2;
  }
  if (isHex.test(str)) {
    base = 16;
    str = str.toLowerCase();
  } else if (isBinary.test(str)) {
    base = 2;
  } else if (isOctal.test(str)) {
    base = 8;
  } else {
    throw Error(invalidArgument + str);
  }
  i = str.search(/p/i);
  if (i > 0) {
    p2 = +str.slice(i + 1);
    str = str.substring(2, i);
  } else {
    str = str.slice(2);
  }
  i = str.indexOf(".");
  isFloat = i >= 0;
  Ctor = x2.constructor;
  if (isFloat) {
    str = str.replace(".", "");
    len = str.length;
    i = len - i;
    divisor = intPow(Ctor, new Ctor(base), i, i * 2);
  }
  xd = convertBase(str, base, BASE);
  xe2 = xd.length - 1;
  for (i = xe2; xd[i] === 0; --i) xd.pop();
  if (i < 0) return new Ctor(x2.s * 0);
  x2.e = getBase10Exponent(xd, xe2);
  x2.d = xd;
  external = false;
  if (isFloat) x2 = divide(x2, divisor, len * 4);
  if (p2) x2 = x2.times(Math.abs(p2) < 54 ? mathpow(2, p2) : Decimal.pow(2, p2));
  external = true;
  return x2;
}
function sine(Ctor, x2) {
  var k2, len = x2.d.length;
  if (len < 3) {
    return x2.isZero() ? x2 : taylorSeries(Ctor, 2, x2, x2);
  }
  k2 = 1.4 * Math.sqrt(len);
  k2 = k2 > 16 ? 16 : k2 | 0;
  x2 = x2.times(1 / tinyPow(5, k2));
  x2 = taylorSeries(Ctor, 2, x2, x2);
  var sin2_x, d5 = new Ctor(5), d16 = new Ctor(16), d20 = new Ctor(20);
  for (; k2--; ) {
    sin2_x = x2.times(x2);
    x2 = x2.times(d5.plus(sin2_x.times(d16.times(sin2_x).minus(d20))));
  }
  return x2;
}
function taylorSeries(Ctor, n, x2, y, isHyperbolic) {
  var j2, t, u, x22, i = 1, pr = Ctor.precision, k2 = Math.ceil(pr / LOG_BASE);
  external = false;
  x22 = x2.times(x2);
  u = new Ctor(y);
  for (; ; ) {
    t = divide(u.times(x22), new Ctor(n++ * n++), pr, 1);
    u = isHyperbolic ? y.plus(t) : y.minus(t);
    y = divide(t.times(x22), new Ctor(n++ * n++), pr, 1);
    t = u.plus(y);
    if (t.d[k2] !== void 0) {
      for (j2 = k2; t.d[j2] === u.d[j2] && j2--; ) ;
      if (j2 == -1) break;
    }
    j2 = u;
    u = y;
    y = t;
    t = j2;
    i++;
  }
  external = true;
  t.d.length = k2 + 1;
  return t;
}
function tinyPow(b2, e) {
  var n = b2;
  while (--e) n *= b2;
  return n;
}
function toLessThanHalfPi(Ctor, x2) {
  var t, isNeg = x2.s < 0, pi = getPi(Ctor, Ctor.precision, 1), halfPi = pi.times(0.5);
  x2 = x2.abs();
  if (x2.lte(halfPi)) {
    quadrant = isNeg ? 4 : 1;
    return x2;
  }
  t = x2.divToInt(pi);
  if (t.isZero()) {
    quadrant = isNeg ? 3 : 2;
  } else {
    x2 = x2.minus(t.times(pi));
    if (x2.lte(halfPi)) {
      quadrant = isOdd(t) ? isNeg ? 2 : 3 : isNeg ? 4 : 1;
      return x2;
    }
    quadrant = isOdd(t) ? isNeg ? 1 : 4 : isNeg ? 3 : 2;
  }
  return x2.minus(pi).abs();
}
function toStringBinary(x2, baseOut, sd, rm) {
  var base, e, i, k2, len, roundUp, str, xd, y, Ctor = x2.constructor, isExp = sd !== void 0;
  if (isExp) {
    checkInt32(sd, 1, MAX_DIGITS);
    if (rm === void 0) rm = Ctor.rounding;
    else checkInt32(rm, 0, 8);
  } else {
    sd = Ctor.precision;
    rm = Ctor.rounding;
  }
  if (!x2.isFinite()) {
    str = nonFiniteToString(x2);
  } else {
    str = finiteToString(x2);
    i = str.indexOf(".");
    if (isExp) {
      base = 2;
      if (baseOut == 16) {
        sd = sd * 4 - 3;
      } else if (baseOut == 8) {
        sd = sd * 3 - 2;
      }
    } else {
      base = baseOut;
    }
    if (i >= 0) {
      str = str.replace(".", "");
      y = new Ctor(1);
      y.e = str.length - i;
      y.d = convertBase(finiteToString(y), 10, base);
      y.e = y.d.length;
    }
    xd = convertBase(str, 10, base);
    e = len = xd.length;
    for (; xd[--len] == 0; ) xd.pop();
    if (!xd[0]) {
      str = isExp ? "0p+0" : "0";
    } else {
      if (i < 0) {
        e--;
      } else {
        x2 = new Ctor(x2);
        x2.d = xd;
        x2.e = e;
        x2 = divide(x2, y, sd, rm, 0, base);
        xd = x2.d;
        e = x2.e;
        roundUp = inexact;
      }
      i = xd[sd];
      k2 = base / 2;
      roundUp = roundUp || xd[sd + 1] !== void 0;
      roundUp = rm < 4 ? (i !== void 0 || roundUp) && (rm === 0 || rm === (x2.s < 0 ? 3 : 2)) : i > k2 || i === k2 && (rm === 4 || roundUp || rm === 6 && xd[sd - 1] & 1 || rm === (x2.s < 0 ? 8 : 7));
      xd.length = sd;
      if (roundUp) {
        for (; ++xd[--sd] > base - 1; ) {
          xd[sd] = 0;
          if (!sd) {
            ++e;
            xd.unshift(1);
          }
        }
      }
      for (len = xd.length; !xd[len - 1]; --len) ;
      for (i = 0, str = ""; i < len; i++) str += NUMERALS.charAt(xd[i]);
      if (isExp) {
        if (len > 1) {
          if (baseOut == 16 || baseOut == 8) {
            i = baseOut == 16 ? 4 : 3;
            for (--len; len % i; len++) str += "0";
            xd = convertBase(str, base, baseOut);
            for (len = xd.length; !xd[len - 1]; --len) ;
            for (i = 1, str = "1."; i < len; i++) str += NUMERALS.charAt(xd[i]);
          } else {
            str = str.charAt(0) + "." + str.slice(1);
          }
        }
        str = str + (e < 0 ? "p" : "p+") + e;
      } else if (e < 0) {
        for (; ++e; ) str = "0" + str;
        str = "0." + str;
      } else {
        if (++e > len) for (e -= len; e--; ) str += "0";
        else if (e < len) str = str.slice(0, e) + "." + str.slice(e);
      }
    }
    str = (baseOut == 16 ? "0x" : baseOut == 2 ? "0b" : baseOut == 8 ? "0o" : "") + str;
  }
  return x2.s < 0 ? "-" + str : str;
}
function truncate(arr, len) {
  if (arr.length > len) {
    arr.length = len;
    return true;
  }
}
function abs(x2) {
  return new this(x2).abs();
}
function acos(x2) {
  return new this(x2).acos();
}
function acosh(x2) {
  return new this(x2).acosh();
}
function add(x2, y) {
  return new this(x2).plus(y);
}
function asin(x2) {
  return new this(x2).asin();
}
function asinh(x2) {
  return new this(x2).asinh();
}
function atan(x2) {
  return new this(x2).atan();
}
function atanh(x2) {
  return new this(x2).atanh();
}
function atan2(y, x2) {
  y = new this(y);
  x2 = new this(x2);
  var r, pr = this.precision, rm = this.rounding, wpr = pr + 4;
  if (!y.s || !x2.s) {
    r = new this(NaN);
  } else if (!y.d && !x2.d) {
    r = getPi(this, wpr, 1).times(x2.s > 0 ? 0.25 : 0.75);
    r.s = y.s;
  } else if (!x2.d || y.isZero()) {
    r = x2.s < 0 ? getPi(this, pr, rm) : new this(0);
    r.s = y.s;
  } else if (!y.d || x2.isZero()) {
    r = getPi(this, wpr, 1).times(0.5);
    r.s = y.s;
  } else if (x2.s < 0) {
    this.precision = wpr;
    this.rounding = 1;
    r = this.atan(divide(y, x2, wpr, 1));
    x2 = getPi(this, wpr, 1);
    this.precision = pr;
    this.rounding = rm;
    r = y.s < 0 ? r.minus(x2) : r.plus(x2);
  } else {
    r = this.atan(divide(y, x2, wpr, 1));
  }
  return r;
}
function cbrt(x2) {
  return new this(x2).cbrt();
}
function ceil(x2) {
  return finalise(x2 = new this(x2), x2.e + 1, 2);
}
function clamp(x2, min2, max2) {
  return new this(x2).clamp(min2, max2);
}
function config(obj) {
  if (!obj || typeof obj !== "object") throw Error(decimalError + "Object expected");
  var i, p2, v2, useDefaults = obj.defaults === true, ps = [
    "precision",
    1,
    MAX_DIGITS,
    "rounding",
    0,
    8,
    "toExpNeg",
    -EXP_LIMIT,
    0,
    "toExpPos",
    0,
    EXP_LIMIT,
    "maxE",
    0,
    EXP_LIMIT,
    "minE",
    -EXP_LIMIT,
    0,
    "modulo",
    0,
    9
  ];
  for (i = 0; i < ps.length; i += 3) {
    if (p2 = ps[i], useDefaults) this[p2] = DEFAULTS[p2];
    if ((v2 = obj[p2]) !== void 0) {
      if (mathfloor(v2) === v2 && v2 >= ps[i + 1] && v2 <= ps[i + 2]) this[p2] = v2;
      else throw Error(invalidArgument + p2 + ": " + v2);
    }
  }
  if (p2 = "crypto", useDefaults) this[p2] = DEFAULTS[p2];
  if ((v2 = obj[p2]) !== void 0) {
    if (v2 === true || v2 === false || v2 === 0 || v2 === 1) {
      if (v2) {
        if (typeof crypto != "undefined" && crypto && (crypto.getRandomValues || crypto.randomBytes)) {
          this[p2] = true;
        } else {
          throw Error(cryptoUnavailable);
        }
      } else {
        this[p2] = false;
      }
    } else {
      throw Error(invalidArgument + p2 + ": " + v2);
    }
  }
  return this;
}
function cos(x2) {
  return new this(x2).cos();
}
function cosh(x2) {
  return new this(x2).cosh();
}
function clone(obj) {
  var i, p2, ps;
  function Decimal2(v2) {
    var e, i2, t, x2 = this;
    if (!(x2 instanceof Decimal2)) return new Decimal2(v2);
    x2.constructor = Decimal2;
    if (isDecimalInstance(v2)) {
      x2.s = v2.s;
      if (external) {
        if (!v2.d || v2.e > Decimal2.maxE) {
          x2.e = NaN;
          x2.d = null;
        } else if (v2.e < Decimal2.minE) {
          x2.e = 0;
          x2.d = [0];
        } else {
          x2.e = v2.e;
          x2.d = v2.d.slice();
        }
      } else {
        x2.e = v2.e;
        x2.d = v2.d ? v2.d.slice() : v2.d;
      }
      return;
    }
    t = typeof v2;
    if (t === "number") {
      if (v2 === 0) {
        x2.s = 1 / v2 < 0 ? -1 : 1;
        x2.e = 0;
        x2.d = [0];
        return;
      }
      if (v2 < 0) {
        v2 = -v2;
        x2.s = -1;
      } else {
        x2.s = 1;
      }
      if (v2 === ~~v2 && v2 < 1e7) {
        for (e = 0, i2 = v2; i2 >= 10; i2 /= 10) e++;
        if (external) {
          if (e > Decimal2.maxE) {
            x2.e = NaN;
            x2.d = null;
          } else if (e < Decimal2.minE) {
            x2.e = 0;
            x2.d = [0];
          } else {
            x2.e = e;
            x2.d = [v2];
          }
        } else {
          x2.e = e;
          x2.d = [v2];
        }
        return;
      }
      if (v2 * 0 !== 0) {
        if (!v2) x2.s = NaN;
        x2.e = NaN;
        x2.d = null;
        return;
      }
      return parseDecimal(x2, v2.toString());
    }
    if (t === "string") {
      if ((i2 = v2.charCodeAt(0)) === 45) {
        v2 = v2.slice(1);
        x2.s = -1;
      } else {
        if (i2 === 43) v2 = v2.slice(1);
        x2.s = 1;
      }
      return isDecimal.test(v2) ? parseDecimal(x2, v2) : parseOther(x2, v2);
    }
    if (t === "bigint") {
      if (v2 < 0) {
        v2 = -v2;
        x2.s = -1;
      } else {
        x2.s = 1;
      }
      return parseDecimal(x2, v2.toString());
    }
    throw Error(invalidArgument + v2);
  }
  Decimal2.prototype = P;
  Decimal2.ROUND_UP = 0;
  Decimal2.ROUND_DOWN = 1;
  Decimal2.ROUND_CEIL = 2;
  Decimal2.ROUND_FLOOR = 3;
  Decimal2.ROUND_HALF_UP = 4;
  Decimal2.ROUND_HALF_DOWN = 5;
  Decimal2.ROUND_HALF_EVEN = 6;
  Decimal2.ROUND_HALF_CEIL = 7;
  Decimal2.ROUND_HALF_FLOOR = 8;
  Decimal2.EUCLID = 9;
  Decimal2.config = Decimal2.set = config;
  Decimal2.clone = clone;
  Decimal2.isDecimal = isDecimalInstance;
  Decimal2.abs = abs;
  Decimal2.acos = acos;
  Decimal2.acosh = acosh;
  Decimal2.add = add;
  Decimal2.asin = asin;
  Decimal2.asinh = asinh;
  Decimal2.atan = atan;
  Decimal2.atanh = atanh;
  Decimal2.atan2 = atan2;
  Decimal2.cbrt = cbrt;
  Decimal2.ceil = ceil;
  Decimal2.clamp = clamp;
  Decimal2.cos = cos;
  Decimal2.cosh = cosh;
  Decimal2.div = div;
  Decimal2.exp = exp;
  Decimal2.floor = floor;
  Decimal2.hypot = hypot;
  Decimal2.ln = ln;
  Decimal2.log = log;
  Decimal2.log10 = log10;
  Decimal2.log2 = log2;
  Decimal2.max = max;
  Decimal2.min = min;
  Decimal2.mod = mod;
  Decimal2.mul = mul;
  Decimal2.pow = pow;
  Decimal2.random = random;
  Decimal2.round = round;
  Decimal2.sign = sign;
  Decimal2.sin = sin;
  Decimal2.sinh = sinh;
  Decimal2.sqrt = sqrt;
  Decimal2.sub = sub;
  Decimal2.sum = sum;
  Decimal2.tan = tan;
  Decimal2.tanh = tanh;
  Decimal2.trunc = trunc;
  if (obj === void 0) obj = {};
  if (obj) {
    if (obj.defaults !== true) {
      ps = ["precision", "rounding", "toExpNeg", "toExpPos", "maxE", "minE", "modulo", "crypto"];
      for (i = 0; i < ps.length; ) if (!obj.hasOwnProperty(p2 = ps[i++])) obj[p2] = this[p2];
    }
  }
  Decimal2.config(obj);
  return Decimal2;
}
function div(x2, y) {
  return new this(x2).div(y);
}
function exp(x2) {
  return new this(x2).exp();
}
function floor(x2) {
  return finalise(x2 = new this(x2), x2.e + 1, 3);
}
function hypot() {
  var i, n, t = new this(0);
  external = false;
  for (i = 0; i < arguments.length; ) {
    n = new this(arguments[i++]);
    if (!n.d) {
      if (n.s) {
        external = true;
        return new this(1 / 0);
      }
      t = n;
    } else if (t.d) {
      t = t.plus(n.times(n));
    }
  }
  external = true;
  return t.sqrt();
}
function isDecimalInstance(obj) {
  return obj instanceof Decimal || obj && obj.toStringTag === tag || false;
}
function ln(x2) {
  return new this(x2).ln();
}
function log(x2, y) {
  return new this(x2).log(y);
}
function log2(x2) {
  return new this(x2).log(2);
}
function log10(x2) {
  return new this(x2).log(10);
}
function max() {
  return maxOrMin(this, arguments, -1);
}
function min() {
  return maxOrMin(this, arguments, 1);
}
function mod(x2, y) {
  return new this(x2).mod(y);
}
function mul(x2, y) {
  return new this(x2).mul(y);
}
function pow(x2, y) {
  return new this(x2).pow(y);
}
function random(sd) {
  var d, e, k2, n, i = 0, r = new this(1), rd = [];
  if (sd === void 0) sd = this.precision;
  else checkInt32(sd, 1, MAX_DIGITS);
  k2 = Math.ceil(sd / LOG_BASE);
  if (!this.crypto) {
    for (; i < k2; ) rd[i++] = Math.random() * 1e7 | 0;
  } else if (crypto.getRandomValues) {
    d = crypto.getRandomValues(new Uint32Array(k2));
    for (; i < k2; ) {
      n = d[i];
      if (n >= 429e7) {
        d[i] = crypto.getRandomValues(new Uint32Array(1))[0];
      } else {
        rd[i++] = n % 1e7;
      }
    }
  } else if (crypto.randomBytes) {
    d = crypto.randomBytes(k2 *= 4);
    for (; i < k2; ) {
      n = d[i] + (d[i + 1] << 8) + (d[i + 2] << 16) + ((d[i + 3] & 127) << 24);
      if (n >= 214e7) {
        crypto.randomBytes(4).copy(d, i);
      } else {
        rd.push(n % 1e7);
        i += 4;
      }
    }
    i = k2 / 4;
  } else {
    throw Error(cryptoUnavailable);
  }
  k2 = rd[--i];
  sd %= LOG_BASE;
  if (k2 && sd) {
    n = mathpow(10, LOG_BASE - sd);
    rd[i] = (k2 / n | 0) * n;
  }
  for (; rd[i] === 0; i--) rd.pop();
  if (i < 0) {
    e = 0;
    rd = [0];
  } else {
    e = -1;
    for (; rd[0] === 0; e -= LOG_BASE) rd.shift();
    for (k2 = 1, n = rd[0]; n >= 10; n /= 10) k2++;
    if (k2 < LOG_BASE) e -= LOG_BASE - k2;
  }
  r.e = e;
  r.d = rd;
  return r;
}
function round(x2) {
  return finalise(x2 = new this(x2), x2.e + 1, this.rounding);
}
function sign(x2) {
  x2 = new this(x2);
  return x2.d ? x2.d[0] ? x2.s : 0 * x2.s : x2.s || NaN;
}
function sin(x2) {
  return new this(x2).sin();
}
function sinh(x2) {
  return new this(x2).sinh();
}
function sqrt(x2) {
  return new this(x2).sqrt();
}
function sub(x2, y) {
  return new this(x2).sub(y);
}
function sum() {
  var i = 0, args = arguments, x2 = new this(args[i]);
  external = false;
  for (; x2.s && ++i < args.length; ) x2 = x2.plus(args[i]);
  external = true;
  return finalise(x2, this.precision, this.rounding);
}
function tan(x2) {
  return new this(x2).tan();
}
function tanh(x2) {
  return new this(x2).tanh();
}
function trunc(x2) {
  return finalise(x2 = new this(x2), x2.e + 1, 1);
}
P[/* @__PURE__ */ Symbol.for("nodejs.util.inspect.custom")] = P.toString;
P[Symbol.toStringTag] = "Decimal";
var Decimal = P.constructor = clone(DEFAULTS);
LN10 = new Decimal(LN10);
PI = new Decimal(PI);

// deps/ucum/pkg/dist/index.js
function operatorToString(op) {
  return op === 1 ? "/" : ".";
}
function mergeUnitLists(left, right, sign2) {
  const result = left.map((u) => ({ ...u }));
  for (const ru of right) {
    const existing = result.find((u) => u.base.code === ru.base.code);
    if (existing) {
      existing.exponent += ru.exponent * sign2;
    } else {
      result.push({ base: ru.base, exponent: ru.exponent * sign2 });
    }
  }
  return result.filter((u) => u.exponent !== 0);
}
function multiplyCanonicals(left, right) {
  return {
    value: left.value.mul(right.value),
    units: mergeUnitLists(left.units, right.units, 1)
  };
}
function divideCanonicals(left, right) {
  return {
    value: left.value.div(right.value),
    units: mergeUnitLists(left.units, right.units, -1)
  };
}
function composeCanonicalUnits(c2) {
  if (!c2 || c2.units.length === 0) {
    return "1";
  }
  const parts = [];
  for (const u of c2.units) {
    if (u.exponent === 0) continue;
    let s = u.base.code;
    if (u.exponent !== 1) {
      s += String(u.exponent);
    }
    parts.push(s);
  }
  if (parts.length === 0) return "1";
  parts.sort();
  return parts.join(".");
}
var PREFIXES = [
  { code: "Y", name: "yotta", value: "1e24" },
  { code: "Z", name: "zetta", value: "1e21" },
  { code: "E", name: "exa", value: "1e18" },
  { code: "P", name: "peta", value: "1e15" },
  { code: "T", name: "tera", value: "1e12" },
  { code: "G", name: "giga", value: "1e9" },
  { code: "M", name: "mega", value: "1e6" },
  { code: "k", name: "kilo", value: "1e3" },
  { code: "h", name: "hecto", value: "1e2" },
  { code: "da", name: "deka", value: "1e1" },
  { code: "d", name: "deci", value: "1e-1" },
  { code: "c", name: "centi", value: "1e-2" },
  { code: "m", name: "milli", value: "1e-3" },
  { code: "u", name: "micro", value: "1e-6" },
  { code: "n", name: "nano", value: "1e-9" },
  { code: "p", name: "pico", value: "1e-12" },
  { code: "f", name: "femto", value: "1e-15" },
  { code: "a", name: "atto", value: "1e-18" },
  { code: "z", name: "zepto", value: "1e-21" },
  { code: "y", name: "yocto", value: "1e-24" },
  { code: "Ki", name: "kibi", value: "1024" },
  { code: "Mi", name: "mebi", value: "1048576" },
  { code: "Gi", name: "gibi", value: "1073741824" },
  { code: "Ti", name: "tebi", value: "1099511627776" }
];
var BASE_UNITS = [
  { code: "m", name: "meter", property: "length", dim: "L" },
  { code: "s", name: "second", property: "time", dim: "T" },
  { code: "g", name: "gram", property: "mass", dim: "M" },
  { code: "rad", name: "radian", property: "plane angle", dim: "A" },
  { code: "K", name: "kelvin", property: "temperature", dim: "C" },
  { code: "C", name: "coulomb", property: "electric charge", dim: "Q" },
  { code: "cd", name: "candela", property: "luminous intensity", dim: "F" }
];
var DEFINED_UNITS = [
  { code: "10*", name: "the number ten for arbitrary powers", property: "number", isMetric: false, isSpecial: false, isArbitrary: false, class: "dimless", value: { unit: "1", value: "10" } },
  { code: "10^", name: "the number ten for arbitrary powers", property: "number", isMetric: false, isSpecial: false, isArbitrary: false, class: "dimless", value: { unit: "1", value: "10" } },
  { code: "[pi]", name: "the number pi", property: "number", isMetric: false, isSpecial: false, isArbitrary: false, class: "dimless", value: { unit: "1", value: "3.1415926535897932384626433832795028841971693993751058209749445923" } },
  { code: "%", name: "percent", property: "fraction", isMetric: false, isSpecial: false, isArbitrary: false, class: "dimless", value: { unit: "10*-2", value: "1" } },
  { code: "[ppth]", name: "parts per thousand", property: "fraction", isMetric: false, isSpecial: false, isArbitrary: false, class: "dimless", value: { unit: "10*-3", value: "1" } },
  { code: "[ppm]", name: "parts per million", property: "fraction", isMetric: false, isSpecial: false, isArbitrary: false, class: "dimless", value: { unit: "10*-6", value: "1" } },
  { code: "[ppb]", name: "parts per billion", property: "fraction", isMetric: false, isSpecial: false, isArbitrary: false, class: "dimless", value: { unit: "10*-9", value: "1" } },
  { code: "[pptr]", name: "parts per trillion", property: "fraction", isMetric: false, isSpecial: false, isArbitrary: false, class: "dimless", value: { unit: "10*-12", value: "1" } },
  { code: "mol", name: "mole", property: "amount of substance", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "10*23", value: "6.02214076" } },
  { code: "sr", name: "steradian", property: "solid angle", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "rad2", value: "1" } },
  { code: "Hz", name: "hertz", property: "frequency", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "s-1", value: "1" } },
  { code: "N", name: "newton", property: "force", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "kg.m/s2", value: "1" } },
  { code: "Pa", name: "pascal", property: "pressure", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "N/m2", value: "1" } },
  { code: "J", name: "joule", property: "energy", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "N.m", value: "1" } },
  { code: "W", name: "watt", property: "power", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "J/s", value: "1" } },
  { code: "A", name: "amp\xE8re", property: "electric current", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "C/s", value: "1" } },
  { code: "V", name: "volt", property: "electric potential", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "J/C", value: "1" } },
  { code: "F", name: "farad", property: "electric capacitance", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "C/V", value: "1" } },
  { code: "Ohm", name: "ohm", property: "electric resistance", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "V/A", value: "1" } },
  { code: "S", name: "siemens", property: "electric conductance", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "Ohm-1", value: "1" } },
  { code: "Wb", name: "weber", property: "magnetic flux", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "V.s", value: "1" } },
  { code: "Cel", name: "degree Celsius", property: "temperature", isMetric: true, isSpecial: true, isArbitrary: false, class: "si", value: { unit: "cel(1 K)", value: "" } },
  { code: "T", name: "tesla", property: "magnetic flux density", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "Wb/m2", value: "1" } },
  { code: "H", name: "henry", property: "inductance", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "Wb/A", value: "1" } },
  { code: "lm", name: "lumen", property: "luminous flux", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "cd.sr", value: "1" } },
  { code: "lx", name: "lux", property: "illuminance", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "lm/m2", value: "1" } },
  { code: "Bq", name: "becquerel", property: "radioactivity", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "s-1", value: "1" } },
  { code: "Gy", name: "gray", property: "energy dose", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "J/kg", value: "1" } },
  { code: "Sv", name: "sievert", property: "dose equivalent", isMetric: true, isSpecial: false, isArbitrary: false, class: "si", value: { unit: "J/kg", value: "1" } },
  { code: "gon", name: "gon", property: "plane angle", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "deg", value: "0.9" } },
  { code: "deg", name: "degree", property: "plane angle", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "[pi].rad/360", value: "2" } },
  { code: "'", name: "minute", property: "plane angle", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "deg/60", value: "1" } },
  { code: "''", name: "second", property: "plane angle", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "'/60", value: "1" } },
  { code: "l", name: "liter", property: "volume", isMetric: true, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "dm3", value: "1" } },
  { code: "L", name: "liter", property: "volume", isMetric: true, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "l", value: "1" } },
  { code: "ar", name: "are", property: "area", isMetric: true, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "m2", value: "100" } },
  { code: "min", name: "minute", property: "time", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "s", value: "60" } },
  { code: "h", name: "hour", property: "time", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "min", value: "60" } },
  { code: "d", name: "day", property: "time", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "h", value: "24" } },
  { code: "a_t", name: "tropical year", property: "time", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "d", value: "365.24219" } },
  { code: "a_j", name: "mean Julian year", property: "time", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "d", value: "365.25" } },
  { code: "a_g", name: "mean Gregorian year", property: "time", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "d", value: "365.2425" } },
  { code: "a", name: "year", property: "time", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "a_j", value: "1" } },
  { code: "wk", name: "week", property: "time", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "d", value: "7" } },
  { code: "mo_s", name: "synodal month", property: "time", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "d", value: "29.53059" } },
  { code: "mo_j", name: "mean Julian month", property: "time", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "a_j/12", value: "1" } },
  { code: "mo_g", name: "mean Gregorian month", property: "time", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "a_g/12", value: "1" } },
  { code: "mo", name: "month", property: "time", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "mo_j", value: "1" } },
  { code: "t", name: "tonne", property: "mass", isMetric: true, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "kg", value: "1e3" } },
  { code: "bar", name: "bar", property: "pressure", isMetric: true, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "Pa", value: "1e5" } },
  { code: "u", name: "unified atomic mass unit", property: "mass", isMetric: true, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "g", value: "1.66053906660e-24" } },
  { code: "eV", name: "electronvolt", property: "energy", isMetric: true, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "[e].V", value: "1" } },
  { code: "AU", name: "astronomic unit", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "Mm", value: "149597.870691" } },
  { code: "pc", name: "parsec", property: "length", isMetric: true, isSpecial: false, isArbitrary: false, class: "iso1000", value: { unit: "m", value: "3.085678e16" } },
  { code: "[c]", name: "velocity of light", property: "velocity", isMetric: true, isSpecial: false, isArbitrary: false, class: "const", value: { unit: "m/s", value: "299792458" } },
  { code: "[h]", name: "Planck constant", property: "action", isMetric: true, isSpecial: false, isArbitrary: false, class: "const", value: { unit: "J.s", value: "6.62607015e-34" } },
  { code: "[k]", name: "Boltzmann constant", property: "(unclassified)", isMetric: true, isSpecial: false, isArbitrary: false, class: "const", value: { unit: "J/K", value: "1.380649e-23" } },
  { code: "[eps_0]", name: "permittivity of vacuum", property: "electric permittivity", isMetric: true, isSpecial: false, isArbitrary: false, class: "const", value: { unit: "F/m", value: "8.854187817e-12" } },
  { code: "[mu_0]", name: "permeability of vacuum", property: "magnetic permeability", isMetric: true, isSpecial: false, isArbitrary: false, class: "const", value: { unit: "4.[pi].10*-7.N/A2", value: "1" } },
  { code: "[e]", name: "elementary charge", property: "electric charge", isMetric: true, isSpecial: false, isArbitrary: false, class: "const", value: { unit: "C", value: "1.602176634e-19" } },
  { code: "[m_e]", name: "electron mass", property: "mass", isMetric: true, isSpecial: false, isArbitrary: false, class: "const", value: { unit: "kg", value: "9.1093837139e-31" } },
  { code: "[m_p]", name: "proton mass", property: "mass", isMetric: true, isSpecial: false, isArbitrary: false, class: "const", value: { unit: "kg", value: "1.67262192595e-27" } },
  { code: "[G]", name: "Newtonian constant of gravitation", property: "(unclassified)", isMetric: true, isSpecial: false, isArbitrary: false, class: "const", value: { unit: "m3.kg-1.s-2", value: "6.67430e-11" } },
  { code: "[g]", name: "standard acceleration of free fall", property: "acceleration", isMetric: true, isSpecial: false, isArbitrary: false, class: "const", value: { unit: "m/s2", value: "980665e-5" } },
  { code: "atm", name: "standard atmosphere", property: "pressure", isMetric: false, isSpecial: false, isArbitrary: false, class: "const", value: { unit: "Pa", value: "101325" } },
  { code: "[ly]", name: "light-year", property: "length", isMetric: true, isSpecial: false, isArbitrary: false, class: "const", value: { unit: "[c].a_j", value: "1" } },
  { code: "gf", name: "gram-force", property: "force", isMetric: true, isSpecial: false, isArbitrary: false, class: "const", value: { unit: "g.[g]", value: "1" } },
  { code: "[lbf_av]", name: "pound force", property: "force", isMetric: false, isSpecial: false, isArbitrary: false, class: "const", value: { unit: "[lb_av].[g]", value: "1" } },
  { code: "Ky", name: "Kayser", property: "lineic number", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "cm-1", value: "1" } },
  { code: "Gal", name: "Gal", property: "acceleration", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "cm/s2", value: "1" } },
  { code: "dyn", name: "dyne", property: "force", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "g.cm/s2", value: "1" } },
  { code: "erg", name: "erg", property: "energy", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "dyn.cm", value: "1" } },
  { code: "P", name: "Poise", property: "dynamic viscosity", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "dyn.s/cm2", value: "1" } },
  { code: "Bi", name: "Biot", property: "electric current", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "A", value: "10" } },
  { code: "St", name: "Stokes", property: "kinematic viscosity", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "cm2/s", value: "1" } },
  { code: "Mx", name: "Maxwell", property: "flux of magnetic induction", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "Wb", value: "1e-8" } },
  { code: "G", name: "Gauss", property: "magnetic flux density", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "T", value: "1e-4" } },
  { code: "Oe", name: "Oersted", property: "magnetic field intensity", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "/[pi].A/m", value: "250" } },
  { code: "Gb", name: "Gilbert", property: "magnetic tension", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "Oe.cm", value: "1" } },
  { code: "sb", name: "stilb", property: "lum. intensity density", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "cd/cm2", value: "1" } },
  { code: "Lmb", name: "Lambert", property: "brightness", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "cd/cm2/[pi]", value: "1" } },
  { code: "ph", name: "phot", property: "illuminance", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "lx", value: "1e-4" } },
  { code: "Ci", name: "Curie", property: "radioactivity", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "Bq", value: "37e9" } },
  { code: "R", name: "Roentgen", property: "ion dose", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "C/kg", value: "2.58e-4" } },
  { code: "RAD", name: "radiation absorbed dose", property: "energy dose", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "erg/g", value: "100" } },
  { code: "REM", name: "radiation equivalent man", property: "dose equivalent", isMetric: true, isSpecial: false, isArbitrary: false, class: "cgs", value: { unit: "RAD", value: "1" } },
  { code: "[in_i]", name: "inch", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "cm", value: "254e-2" } },
  { code: "[ft_i]", name: "foot", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "[in_i]", value: "12" } },
  { code: "[yd_i]", name: "yard", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "[ft_i]", value: "3" } },
  { code: "[mi_i]", name: "mile", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "[ft_i]", value: "5280" } },
  { code: "[fth_i]", name: "fathom", property: "depth of water", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "[ft_i]", value: "6" } },
  { code: "[nmi_i]", name: "nautical mile", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "m", value: "1852" } },
  { code: "[kn_i]", name: "knot", property: "velocity", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "[nmi_i]/h", value: "1" } },
  { code: "[sin_i]", name: "square inch", property: "area", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "[in_i]2", value: "1" } },
  { code: "[sft_i]", name: "square foot", property: "area", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "[ft_i]2", value: "1" } },
  { code: "[syd_i]", name: "square yard", property: "area", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "[yd_i]2", value: "1" } },
  { code: "[cin_i]", name: "cubic inch", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "[in_i]3", value: "1" } },
  { code: "[cft_i]", name: "cubic foot", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "[ft_i]3", value: "1" } },
  { code: "[cyd_i]", name: "cubic yard", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "[yd_i]3", value: "1" } },
  { code: "[bf_i]", name: "board foot", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "[in_i]3", value: "144" } },
  { code: "[cr_i]", name: "cord", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "[ft_i]3", value: "128" } },
  { code: "[mil_i]", name: "mil", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "[in_i]", value: "1e-3" } },
  { code: "[cml_i]", name: "circular mil", property: "area", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "[pi]/4.[mil_i]2", value: "1" } },
  { code: "[hd_i]", name: "hand", property: "height of horses", isMetric: false, isSpecial: false, isArbitrary: false, class: "intcust", value: { unit: "[in_i]", value: "4" } },
  { code: "[ft_us]", name: "foot", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "m/3937", value: "1200" } },
  { code: "[yd_us]", name: "yard", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "[ft_us]", value: "3" } },
  { code: "[in_us]", name: "inch", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "[ft_us]/12", value: "1" } },
  { code: "[rd_us]", name: "rod", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "[ft_us]", value: "16.5" } },
  { code: "[ch_us]", name: "Gunter's chain", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "[rd_us]", value: "4" } },
  { code: "[lk_us]", name: "link for Gunter's chain", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "[ch_us]/100", value: "1" } },
  { code: "[rch_us]", name: "Ramden's chain", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "[ft_us]", value: "100" } },
  { code: "[rlk_us]", name: "link for Ramden's chain", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "[rch_us]/100", value: "1" } },
  { code: "[fth_us]", name: "fathom", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "[ft_us]", value: "6" } },
  { code: "[fur_us]", name: "furlong", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "[rd_us]", value: "40" } },
  { code: "[mi_us]", name: "mile", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "[fur_us]", value: "8" } },
  { code: "[acr_us]", name: "acre", property: "area", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "[rd_us]2", value: "160" } },
  { code: "[srd_us]", name: "square rod", property: "area", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "[rd_us]2", value: "1" } },
  { code: "[smi_us]", name: "square mile", property: "area", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "[mi_us]2", value: "1" } },
  { code: "[sct]", name: "section", property: "area", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "[mi_us]2", value: "1" } },
  { code: "[twp]", name: "township", property: "area", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "[sct]", value: "36" } },
  { code: "[mil_us]", name: "mil", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-lengths", value: { unit: "[in_us]", value: "1e-3" } },
  { code: "[in_br]", name: "inch", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-length", value: { unit: "cm", value: "2.539998" } },
  { code: "[ft_br]", name: "foot", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-length", value: { unit: "[in_br]", value: "12" } },
  { code: "[rd_br]", name: "rod", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-length", value: { unit: "[ft_br]", value: "16.5" } },
  { code: "[ch_br]", name: "Gunter's chain", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-length", value: { unit: "[rd_br]", value: "4" } },
  { code: "[lk_br]", name: "link for Gunter's chain", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-length", value: { unit: "[ch_br]/100", value: "1" } },
  { code: "[fth_br]", name: "fathom", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-length", value: { unit: "[ft_br]", value: "6" } },
  { code: "[pc_br]", name: "pace", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-length", value: { unit: "[ft_br]", value: "2.5" } },
  { code: "[yd_br]", name: "yard", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-length", value: { unit: "[ft_br]", value: "3" } },
  { code: "[mi_br]", name: "mile", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-length", value: { unit: "[ft_br]", value: "5280" } },
  { code: "[nmi_br]", name: "nautical mile", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-length", value: { unit: "[ft_br]", value: "6080" } },
  { code: "[kn_br]", name: "knot", property: "velocity", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-length", value: { unit: "[nmi_br]/h", value: "1" } },
  { code: "[acr_br]", name: "acre", property: "area", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-length", value: { unit: "[yd_br]2", value: "4840" } },
  { code: "[gal_us]", name: "Queen\xA0Anne's wine gallon", property: "fluid volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[in_i]3", value: "231" } },
  { code: "[bbl_us]", name: "barrel", property: "fluid volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[gal_us]", value: "42" } },
  { code: "[qt_us]", name: "quart", property: "fluid volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[gal_us]/4", value: "1" } },
  { code: "[pt_us]", name: "pint", property: "fluid volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[qt_us]/2", value: "1" } },
  { code: "[gil_us]", name: "gill", property: "fluid volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[pt_us]/4", value: "1" } },
  { code: "[foz_us]", name: "fluid ounce", property: "fluid volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[gil_us]/4", value: "1" } },
  { code: "[fdr_us]", name: "fluid dram", property: "fluid volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[foz_us]/8", value: "1" } },
  { code: "[min_us]", name: "minim", property: "fluid volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[fdr_us]/60", value: "1" } },
  { code: "[crd_us]", name: "cord", property: "fluid volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[ft_i]3", value: "128" } },
  { code: "[bu_us]", name: "bushel", property: "dry volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[in_i]3", value: "2150.42" } },
  { code: "[gal_wi]", name: "historical winchester gallon", property: "dry volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[bu_us]/8", value: "1" } },
  { code: "[pk_us]", name: "peck", property: "dry volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[bu_us]/4", value: "1" } },
  { code: "[dqt_us]", name: "dry quart", property: "dry volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[pk_us]/8", value: "1" } },
  { code: "[dpt_us]", name: "dry pint", property: "dry volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[dqt_us]/2", value: "1" } },
  { code: "[tbs_us]", name: "tablespoon", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[foz_us]/2", value: "1" } },
  { code: "[tsp_us]", name: "teaspoon", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[tbs_us]/3", value: "1" } },
  { code: "[cup_us]", name: "cup", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "[tbs_us]", value: "16" } },
  { code: "[foz_m]", name: "metric fluid ounce", property: "fluid volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "mL", value: "30" } },
  { code: "[cup_m]", name: "metric cup", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "mL", value: "240" } },
  { code: "[tsp_m]", name: "metric teaspoon", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "mL", value: "5" } },
  { code: "[tbs_m]", name: "metric tablespoon", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "us-volumes", value: { unit: "mL", value: "15" } },
  { code: "[gal_br]", name: "gallon", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-volumes", value: { unit: "l", value: "4.54609" } },
  { code: "[pk_br]", name: "peck", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-volumes", value: { unit: "[gal_br]", value: "2" } },
  { code: "[bu_br]", name: "bushel", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-volumes", value: { unit: "[pk_br]", value: "4" } },
  { code: "[qt_br]", name: "quart", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-volumes", value: { unit: "[gal_br]/4", value: "1" } },
  { code: "[pt_br]", name: "pint", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-volumes", value: { unit: "[qt_br]/2", value: "1" } },
  { code: "[gil_br]", name: "gill", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-volumes", value: { unit: "[pt_br]/4", value: "1" } },
  { code: "[foz_br]", name: "fluid ounce", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-volumes", value: { unit: "[gil_br]/5", value: "1" } },
  { code: "[fdr_br]", name: "fluid dram", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-volumes", value: { unit: "[foz_br]/8", value: "1" } },
  { code: "[min_br]", name: "minim", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "brit-volumes", value: { unit: "[fdr_br]/60", value: "1" } },
  { code: "[gr]", name: "grain", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "avoirdupois", value: { unit: "mg", value: "64.79891" } },
  { code: "[lb_av]", name: "pound", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "avoirdupois", value: { unit: "[gr]", value: "7000" } },
  { code: "[oz_av]", name: "ounce", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "avoirdupois", value: { unit: "[lb_av]/16", value: "1" } },
  { code: "[dr_av]", name: "dram", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "avoirdupois", value: { unit: "[oz_av]/16", value: "1" } },
  { code: "[scwt_av]", name: "short hundredweight", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "avoirdupois", value: { unit: "[lb_av]", value: "100" } },
  { code: "[lcwt_av]", name: "long hundredweight", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "avoirdupois", value: { unit: "[lb_av]", value: "112" } },
  { code: "[ston_av]", name: "short ton", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "avoirdupois", value: { unit: "[scwt_av]", value: "20" } },
  { code: "[lton_av]", name: "long ton", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "avoirdupois", value: { unit: "[lcwt_av]", value: "20" } },
  { code: "[stone_av]", name: "stone", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "avoirdupois", value: { unit: "[lb_av]", value: "14" } },
  { code: "[pwt_tr]", name: "pennyweight", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "troy", value: { unit: "[gr]", value: "24" } },
  { code: "[oz_tr]", name: "ounce", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "troy", value: { unit: "[pwt_tr]", value: "20" } },
  { code: "[lb_tr]", name: "pound", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "troy", value: { unit: "[oz_tr]", value: "12" } },
  { code: "[sc_ap]", name: "scruple", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "apoth", value: { unit: "[gr]", value: "20" } },
  { code: "[dr_ap]", name: "dram", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "apoth", value: { unit: "[sc_ap]", value: "3" } },
  { code: "[oz_ap]", name: "ounce", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "apoth", value: { unit: "[dr_ap]", value: "8" } },
  { code: "[lb_ap]", name: "pound", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "apoth", value: { unit: "[oz_ap]", value: "12" } },
  { code: "[oz_m]", name: "metric ounce", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "apoth", value: { unit: "g", value: "28" } },
  { code: "[lne]", name: "line", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "typeset", value: { unit: "[in_i]/12", value: "1" } },
  { code: "[pnt]", name: "point", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "typeset", value: { unit: "[lne]/6", value: "1" } },
  { code: "[pca]", name: "pica", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "typeset", value: { unit: "[pnt]", value: "12" } },
  { code: "[pnt_pr]", name: "Printer's point", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "typeset", value: { unit: "[in_i]", value: "0.013837" } },
  { code: "[pca_pr]", name: "Printer's pica", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "typeset", value: { unit: "[pnt_pr]", value: "12" } },
  { code: "[pied]", name: "pied", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "typeset", value: { unit: "cm", value: "32.48" } },
  { code: "[pouce]", name: "pouce", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "typeset", value: { unit: "[pied]/12", value: "1" } },
  { code: "[ligne]", name: "ligne", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "typeset", value: { unit: "[pouce]/12", value: "1" } },
  { code: "[didot]", name: "didot", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "typeset", value: { unit: "[ligne]/6", value: "1" } },
  { code: "[cicero]", name: "cicero", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "typeset", value: { unit: "[didot]", value: "12" } },
  { code: "[degF]", name: "degree Fahrenheit", property: "temperature", isMetric: false, isSpecial: true, isArbitrary: false, class: "heat", value: { unit: "degf(5 K/9)", value: "" } },
  { code: "[degR]", name: "degree Rankine", property: "temperature", isMetric: false, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "K/9", value: "5" } },
  { code: "[degRe]", name: "degree R\xE9aumur", property: "temperature", isMetric: false, isSpecial: true, isArbitrary: false, class: "heat", value: { unit: "degre(5 K/4)", value: "" } },
  { code: "cal_[15]", name: "calorie at 15\xA0\xB0C", property: "energy", isMetric: true, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "J", value: "4.18580" } },
  { code: "cal_[20]", name: "calorie at 20\xA0\xB0C", property: "energy", isMetric: true, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "J", value: "4.18190" } },
  { code: "cal_m", name: "mean calorie", property: "energy", isMetric: true, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "J", value: "4.19002" } },
  { code: "cal_IT", name: "international table calorie", property: "energy", isMetric: true, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "J", value: "4.1868" } },
  { code: "cal_th", name: "thermochemical calorie", property: "energy", isMetric: true, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "J", value: "4.184" } },
  { code: "cal", name: "calorie", property: "energy", isMetric: true, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "cal_th", value: "1" } },
  { code: "[Cal]", name: "nutrition label Calories", property: "energy", isMetric: false, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "kcal_th", value: "1" } },
  { code: "[Btu_39]", name: "British thermal unit at 39\xA0\xB0F", property: "energy", isMetric: false, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "kJ", value: "1.05967" } },
  { code: "[Btu_59]", name: "British thermal unit at 59\xA0\xB0F", property: "energy", isMetric: false, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "kJ", value: "1.05480" } },
  { code: "[Btu_60]", name: "British thermal unit at 60\xA0\xB0F", property: "energy", isMetric: false, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "kJ", value: "1.05468" } },
  { code: "[Btu_m]", name: "mean British thermal unit", property: "energy", isMetric: false, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "kJ", value: "1.05587" } },
  { code: "[Btu_IT]", name: "international table British thermal unit", property: "energy", isMetric: false, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "kJ", value: "1.05505585262" } },
  { code: "[Btu_th]", name: "thermochemical British thermal unit", property: "energy", isMetric: false, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "kJ", value: "1.054350" } },
  { code: "[Btu]", name: "British thermal unit", property: "energy", isMetric: false, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "[Btu_th]", value: "1" } },
  { code: "[HP]", name: "horsepower", property: "power", isMetric: false, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "[ft_i].[lbf_av]/s", value: "550" } },
  { code: "tex", name: "tex", property: "linear mass density (of textile thread)", isMetric: true, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "g/km", value: "1" } },
  { code: "[den]", name: "Denier", property: "linear mass density (of textile thread)", isMetric: false, isSpecial: false, isArbitrary: false, class: "heat", value: { unit: "g/9/km", value: "1" } },
  { code: "m[H2O]", name: "meter of water column", property: "pressure", isMetric: true, isSpecial: false, isArbitrary: false, class: "clinical", value: { unit: "kPa", value: "980665e-5" } },
  { code: "m[Hg]", name: "meter of mercury column", property: "pressure", isMetric: true, isSpecial: false, isArbitrary: false, class: "clinical", value: { unit: "kPa", value: "133.3220" } },
  { code: "[in_i'H2O]", name: "inch of water column", property: "pressure", isMetric: false, isSpecial: false, isArbitrary: false, class: "clinical", value: { unit: "m[H2O].[in_i]/m", value: "1" } },
  { code: "[in_i'Hg]", name: "inch of mercury column", property: "pressure", isMetric: false, isSpecial: false, isArbitrary: false, class: "clinical", value: { unit: "m[Hg].[in_i]/m", value: "1" } },
  { code: "[PRU]", name: "peripheral vascular resistance unit", property: "fluid resistance", isMetric: false, isSpecial: false, isArbitrary: false, class: "clinical", value: { unit: "mm[Hg].s/ml", value: "1" } },
  { code: "[wood'U]", name: "Wood unit", property: "fluid resistance", isMetric: false, isSpecial: false, isArbitrary: false, class: "clinical", value: { unit: "mm[Hg].min/L", value: "1" } },
  { code: "[diop]", name: "diopter", property: "refraction of a lens", isMetric: false, isSpecial: false, isArbitrary: false, class: "clinical", value: { unit: "/m", value: "1" } },
  { code: "[p'diop]", name: "prism diopter", property: "refraction of a prism", isMetric: false, isSpecial: true, isArbitrary: false, class: "clinical", value: { unit: "100tan(1 rad)", value: "" } },
  { code: "%[slope]", name: "percent of slope", property: "slope", isMetric: false, isSpecial: true, isArbitrary: false, class: "clinical", value: { unit: "100tan(1 rad)", value: "" } },
  { code: "[mesh_i]", name: "mesh", property: "lineic number", isMetric: false, isSpecial: false, isArbitrary: false, class: "clinical", value: { unit: "/[in_i]", value: "1" } },
  { code: "[Ch]", name: "Charri\xE8re", property: "gauge of catheters", isMetric: false, isSpecial: false, isArbitrary: false, class: "clinical", value: { unit: "mm/3", value: "1" } },
  { code: "[drp]", name: "drop", property: "volume", isMetric: false, isSpecial: false, isArbitrary: false, class: "clinical", value: { unit: "ml/20", value: "1" } },
  { code: "[hnsf'U]", name: "Hounsfield unit", property: "x-ray attenuation", isMetric: false, isSpecial: false, isArbitrary: false, class: "clinical", value: { unit: "1", value: "1" } },
  { code: "[MET]", name: "metabolic equivalent", property: "metabolic cost of physical activity", isMetric: false, isSpecial: false, isArbitrary: false, class: "clinical", value: { unit: "mL/min/kg", value: "3.5" } },
  { code: "[hp'_X]", name: "homeopathic potency of decimal series (retired)", property: "homeopathic potency (retired)", isMetric: false, isSpecial: true, isArbitrary: false, class: "clinical", value: { unit: "hpX(1 1)", value: "" } },
  { code: "[hp'_C]", name: "homeopathic potency of centesimal series (retired)", property: "homeopathic potency (retired)", isMetric: false, isSpecial: true, isArbitrary: false, class: "clinical", value: { unit: "hpC(1 1)", value: "" } },
  { code: "[hp'_M]", name: "homeopathic potency of millesimal series (retired)", property: "homeopathic potency (retired)", isMetric: false, isSpecial: true, isArbitrary: false, class: "clinical", value: { unit: "hpM(1 1)", value: "" } },
  { code: "[hp'_Q]", name: "homeopathic potency of quintamillesimal series (retired)", property: "homeopathic potency (retired)", isMetric: false, isSpecial: true, isArbitrary: false, class: "clinical", value: { unit: "hpQ(1 1)", value: "" } },
  { code: "[hp_X]", name: "homeopathic potency of decimal hahnemannian series", property: "homeopathic potency (Hahnemann)", isMetric: false, isSpecial: false, isArbitrary: true, class: "clinical", value: { unit: "1", value: "1" } },
  { code: "[hp_C]", name: "homeopathic potency of centesimal hahnemannian series", property: "homeopathic potency (Hahnemann)", isMetric: false, isSpecial: false, isArbitrary: true, class: "clinical", value: { unit: "1", value: "1" } },
  { code: "[hp_M]", name: "homeopathic potency of millesimal hahnemannian series", property: "homeopathic potency (Hahnemann)", isMetric: false, isSpecial: false, isArbitrary: true, class: "clinical", value: { unit: "1", value: "1" } },
  { code: "[hp_Q]", name: "homeopathic potency of quintamillesimal hahnemannian series", property: "homeopathic potency (Hahnemann)", isMetric: false, isSpecial: false, isArbitrary: true, class: "clinical", value: { unit: "1", value: "1" } },
  { code: "[kp_X]", name: "homeopathic potency of decimal korsakovian series", property: "homeopathic potency (Korsakov)", isMetric: false, isSpecial: false, isArbitrary: true, class: "clinical", value: { unit: "1", value: "1" } },
  { code: "[kp_C]", name: "homeopathic potency of centesimal korsakovian series", property: "homeopathic potency (Korsakov)", isMetric: false, isSpecial: false, isArbitrary: true, class: "clinical", value: { unit: "1", value: "1" } },
  { code: "[kp_M]", name: "homeopathic potency of millesimal korsakovian series", property: "homeopathic potency (Korsakov)", isMetric: false, isSpecial: false, isArbitrary: true, class: "clinical", value: { unit: "1", value: "1" } },
  { code: "[kp_Q]", name: "homeopathic potency of quintamillesimal korsakovian series", property: "homeopathic potency (Korsakov)", isMetric: false, isSpecial: false, isArbitrary: true, class: "clinical", value: { unit: "1", value: "1" } },
  { code: "eq", name: "equivalents", property: "amount of substance", isMetric: true, isSpecial: false, isArbitrary: false, class: "chemical", value: { unit: "mol", value: "1" } },
  { code: "osm", name: "osmole", property: "amount of substance (dissolved particles)", isMetric: true, isSpecial: false, isArbitrary: false, class: "chemical", value: { unit: "mol", value: "1" } },
  { code: "[pH]", name: "pH", property: "acidity", isMetric: false, isSpecial: true, isArbitrary: false, class: "chemical", value: { unit: "pH(1 mol/l)", value: "" } },
  { code: "g%", name: "gram percent", property: "mass concentration", isMetric: true, isSpecial: false, isArbitrary: false, class: "chemical", value: { unit: "g/dl", value: "1" } },
  { code: "[S]", name: "Svedberg unit", property: "sedimentation coefficient", isMetric: false, isSpecial: false, isArbitrary: false, class: "chemical", value: { unit: "10*-13.s", value: "1" } },
  { code: "[HPF]", name: "high power field", property: "view area in microscope", isMetric: false, isSpecial: false, isArbitrary: false, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[LPF]", name: "low power field", property: "view area in microscope", isMetric: false, isSpecial: false, isArbitrary: false, class: "chemical", value: { unit: "1", value: "100" } },
  { code: "kat", name: "katal", property: "catalytic activity", isMetric: true, isSpecial: false, isArbitrary: false, class: "chemical", value: { unit: "mol/s", value: "1" } },
  { code: "U", name: "Unit", property: "catalytic activity", isMetric: true, isSpecial: false, isArbitrary: false, class: "chemical", value: { unit: "umol/min", value: "1" } },
  { code: "[iU]", name: "international unit", property: "arbitrary", isMetric: true, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[IU]", name: "international unit", property: "arbitrary", isMetric: true, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "[iU]", value: "1" } },
  { code: "[arb'U]", name: "arbitrary unit", property: "arbitrary", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[USP'U]", name: "United States Pharmacopeia unit", property: "arbitrary", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[GPL'U]", name: "GPL unit", property: "biologic activity of anticardiolipin IgG", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[MPL'U]", name: "MPL unit", property: "biologic activity of anticardiolipin IgM", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[APL'U]", name: "APL unit", property: "biologic activity of anticardiolipin IgA", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[beth'U]", name: "Bethesda unit", property: "biologic activity of factor VIII inhibitor", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[anti'Xa'U]", name: "anti factor Xa unit", property: "biologic activity of factor Xa inhibitor (heparin)", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[todd'U]", name: "Todd unit", property: "biologic activity antistreptolysin O", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[dye'U]", name: "Dye unit", property: "biologic activity of amylase", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[smgy'U]", name: "Somogyi unit", property: "biologic activity of amylase", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[bdsk'U]", name: "Bodansky unit", property: "biologic activity of phosphatase", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[ka'U]", name: "King-Armstrong unit", property: "biologic activity of phosphatase", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[knk'U]", name: "Kunkel unit", property: "arbitrary biologic activity", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[mclg'U]", name: "Mac Lagan unit", property: "arbitrary biologic activity", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[tb'U]", name: "tuberculin unit", property: "biologic activity of tuberculin", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[CCID_50]", name: "50% cell culture infectious dose", property: "biologic activity (infectivity) of an infectious agent preparation", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[TCID_50]", name: "50% tissue culture infectious dose", property: "biologic activity (infectivity) of an infectious agent preparation", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[EID_50]", name: "50% embryo infectious dose", property: "biologic activity (infectivity) of an infectious agent preparation", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[PFU]", name: "plaque forming units", property: "amount of an infectious agent", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[FFU]", name: "focus forming units", property: "amount of an infectious agent", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[CFU]", name: "colony forming units", property: "amount of a proliferating organism", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[IR]", name: "index of reactivity", property: "amount of an allergen calibrated through in-vivo testing using the Stallergenes\xAE method", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[BAU]", name: "bioequivalent allergen unit", property: "amount of an allergen calibrated through in-vivo testing based on the ID50EAL method of (intradermal dilution for 50mm sum of erythema diameters", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[AU]", name: "allergen unit", property: "procedure defined amount of an allergen using some reference standard", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[Amb'a'1'U]", name: "allergen unit for Ambrosia artemisiifolia", property: "procedure defined amount of the major allergen of ragweed", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[PNU]", name: "protein nitrogen unit", property: "procedure defined amount of a protein substance", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[Lf]", name: "Limit of flocculation", property: "procedure defined amount of an antigen substance", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[D'ag'U]", name: "D-antigen unit", property: "procedure defined amount of a poliomyelitis d-antigen substance", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[FEU]", name: "fibrinogen equivalent unit", property: "amount of fibrinogen broken down into the measured d-dimers", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[ELU]", name: "ELISA unit", property: "arbitrary ELISA unit", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "[EU]", name: "Ehrlich unit", property: "Ehrlich unit", isMetric: false, isSpecial: false, isArbitrary: true, class: "chemical", value: { unit: "1", value: "1" } },
  { code: "Np", name: "neper", property: "level", isMetric: true, isSpecial: true, isArbitrary: false, class: "levels", value: { unit: "ln(1 1)", value: "" } },
  { code: "B", name: "bel", property: "level", isMetric: true, isSpecial: true, isArbitrary: false, class: "levels", value: { unit: "lg(1 1)", value: "" } },
  { code: "B[SPL]", name: "bel sound pressure", property: "pressure level", isMetric: true, isSpecial: true, isArbitrary: false, class: "levels", value: { unit: "2lg(2 10*-5.Pa)", value: "" } },
  { code: "B[V]", name: "bel volt", property: "electric potential level", isMetric: true, isSpecial: true, isArbitrary: false, class: "levels", value: { unit: "2lg(1 V)", value: "" } },
  { code: "B[mV]", name: "bel millivolt", property: "electric potential level", isMetric: true, isSpecial: true, isArbitrary: false, class: "levels", value: { unit: "2lg(1 mV)", value: "" } },
  { code: "B[uV]", name: "bel microvolt", property: "electric potential level", isMetric: true, isSpecial: true, isArbitrary: false, class: "levels", value: { unit: "2lg(1 uV)", value: "" } },
  { code: "B[10.nV]", name: "bel 10 nanovolt", property: "electric potential level", isMetric: true, isSpecial: true, isArbitrary: false, class: "levels", value: { unit: "2lg(10 nV)", value: "" } },
  { code: "B[W]", name: "bel watt", property: "power level", isMetric: true, isSpecial: true, isArbitrary: false, class: "levels", value: { unit: "lg(1 W)", value: "" } },
  { code: "B[kW]", name: "bel kilowatt", property: "power level", isMetric: true, isSpecial: true, isArbitrary: false, class: "levels", value: { unit: "lg(1 kW)", value: "" } },
  { code: "st", name: "stere", property: "volume", isMetric: true, isSpecial: false, isArbitrary: false, class: "misc", value: { unit: "m3", value: "1" } },
  { code: "Ao", name: "\xC5ngstr\xF6m", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "misc", value: { unit: "nm", value: "0.1" } },
  { code: "b", name: "barn", property: "action area", isMetric: false, isSpecial: false, isArbitrary: false, class: "misc", value: { unit: "fm2", value: "100" } },
  { code: "att", name: "technical atmosphere", property: "pressure", isMetric: false, isSpecial: false, isArbitrary: false, class: "misc", value: { unit: "kgf/cm2", value: "1" } },
  { code: "mho", name: "mho", property: "electric conductance", isMetric: true, isSpecial: false, isArbitrary: false, class: "misc", value: { unit: "S", value: "1" } },
  { code: "[psi]", name: "pound per square inch", property: "pressure", isMetric: false, isSpecial: false, isArbitrary: false, class: "misc", value: { unit: "[lbf_av]/[in_i]2", value: "1" } },
  { code: "circ", name: "circle", property: "plane angle", isMetric: false, isSpecial: false, isArbitrary: false, class: "misc", value: { unit: "[pi].rad", value: "2" } },
  { code: "sph", name: "sphere", property: "solid angle", isMetric: false, isSpecial: false, isArbitrary: false, class: "misc", value: { unit: "[pi].sr", value: "4" } },
  { code: "[car_m]", name: "metric carat", property: "mass", isMetric: false, isSpecial: false, isArbitrary: false, class: "misc", value: { unit: "g", value: "2e-1" } },
  { code: "[car_Au]", name: "carat of gold alloys", property: "mass fraction", isMetric: false, isSpecial: false, isArbitrary: false, class: "misc", value: { unit: "/24", value: "1" } },
  { code: "[smoot]", name: "Smoot", property: "length", isMetric: false, isSpecial: false, isArbitrary: false, class: "misc", value: { unit: "[in_i]", value: "67" } },
  { code: "[m/s2/Hz^(1/2)]", name: "meter per square seconds per square root of hertz", property: "amplitude spectral density", isMetric: false, isSpecial: true, isArbitrary: false, class: "misc", value: { unit: "sqrt(1 m2/s4/Hz)", value: "" } },
  { code: "[NTU]", name: "Nephelometric Turbidity Unit", property: "turbidity", isMetric: false, isSpecial: false, isArbitrary: false, class: "misc", value: { unit: "1", value: "1" } },
  { code: "[FNU]", name: "Formazin Nephelometric Unit", property: "turbidity", isMetric: false, isSpecial: false, isArbitrary: false, class: "misc", value: { unit: "1", value: "1" } },
  { code: "bit_s", name: "bit", property: "amount of information", isMetric: false, isSpecial: true, isArbitrary: false, class: "infotech", value: { unit: "ld(1 1)", value: "" } },
  { code: "bit", name: "bit", property: "amount of information", isMetric: true, isSpecial: false, isArbitrary: false, class: "infotech", value: { unit: "1", value: "1" } },
  { code: "By", name: "byte", property: "amount of information", isMetric: true, isSpecial: false, isArbitrary: false, class: "infotech", value: { unit: "bit", value: "8" } },
  { code: "Bd", name: "baud", property: "signal transmission rate", isMetric: true, isSpecial: false, isArbitrary: false, class: "infotech", value: { unit: "/s", value: "1" } }
];
var UcumValidationError = class extends Error {
  code;
  offset;
  constructor(code, message, offset = -1) {
    const msg = offset >= 0 ? `invalid UCUM code "${code}" at position ${offset}: ${message}` : `invalid UCUM code "${code}": ${message}`;
    super(msg);
    this.name = "UcumValidationError";
    this.code = code;
    this.offset = offset;
  }
};
var UcumConversionError = class extends Error {
  from;
  to;
  constructor(from, to, message) {
    super(`cannot convert "${from}" to "${to}": ${message}`);
    this.name = "UcumConversionError";
    this.from = from;
    this.to = to;
  }
};
var Model = class {
  prefixes;
  baseUnits;
  definedUnits;
  prefixByCode;
  unitByCode;
  constructor(prefixes, baseUnits, definedUnits) {
    this.prefixes = prefixes;
    this.baseUnits = baseUnits;
    this.definedUnits = definedUnits;
    this.prefixByCode = /* @__PURE__ */ new Map();
    for (const p2 of prefixes) {
      this.prefixByCode.set(p2.code, p2);
    }
    this.unitByCode = /* @__PURE__ */ new Map();
    for (const bu of baseUnits) {
      this.unitByCode.set(bu.code, {
        code: bu.code,
        name: bu.name,
        property: bu.property,
        isBase: true,
        isMetric: false,
        isSpecial: false,
        isArbitrary: false,
        dim: bu.dim,
        value: null,
        class: ""
      });
    }
    for (const du of definedUnits) {
      this.unitByCode.set(du.code, {
        code: du.code,
        name: du.name,
        property: du.property,
        isMetric: du.isMetric,
        isSpecial: du.isSpecial,
        isArbitrary: du.isArbitrary,
        isBase: false,
        dim: "",
        value: du.value,
        class: du.class
      });
    }
  }
  getUnit(code) {
    return this.unitByCode.get(code);
  }
  getPrefix(code) {
    return this.prefixByCode.get(code);
  }
};
function buildModel(rawPrefixes, rawBaseUnits, rawDefinedUnits) {
  const prefixes = rawPrefixes.map((p2) => ({
    code: p2.code,
    name: p2.name,
    value: new Decimal(p2.value)
  }));
  const baseUnits = rawBaseUnits.map((bu) => ({
    code: bu.code,
    name: bu.name,
    property: bu.property,
    dim: bu.dim
  }));
  const definedUnits = rawDefinedUnits.map((du) => ({
    code: du.code,
    name: du.name,
    property: du.property,
    isMetric: du.isMetric,
    isSpecial: du.isSpecial,
    isArbitrary: du.isArbitrary,
    class: du.class,
    value: du.value ? {
      unit: du.value.unit,
      text: "",
      value: du.value.value === "" ? new Decimal(1) : new Decimal(du.value.value)
    } : null
  }));
  return new Model(prefixes, baseUnits, definedUnits);
}
function isDigit(ch) {
  return ch >= "0" && ch <= "9";
}
function isSymbolChar(ch) {
  const code = ch.charCodeAt(0);
  if (code >= 65 && code <= 90 || code >= 97 && code <= 122) return true;
  if (ch === "%" || ch === "*" || ch === "^" || ch === "'" || ch === '"' || ch === "_") return true;
  return false;
}
var Lexer = class {
  source;
  index;
  _token = "";
  _type = 0;
  constructor(source) {
    this.source = source;
    this.index = 0;
    this.consume();
  }
  /** Advance the lexer to the next token. */
  consume() {
    this._token = "";
    this._type = 0;
    if (this.index >= this.source.length) {
      return;
    }
    const ch = this.source[this.index];
    switch (ch) {
      case "/":
        this._token = "/";
        this._type = 3;
        this.index++;
        return;
      case ".":
        this._token = ".";
        this._type = 4;
        this.index++;
        return;
      case "(":
        this._token = "(";
        this._type = 5;
        this.index++;
        return;
      case ")":
        this._token = ")";
        this._type = 6;
        this.index++;
        return;
    }
    if (ch === "{") {
      this.readAnnotation();
      return;
    }
    if (ch === "+" || ch === "-") {
      this.readSignedNumber();
      return;
    }
    this.readGeneralToken();
  }
  readAnnotation() {
    const start = this.index;
    this.index++;
    while (this.index < this.source.length) {
      const code = this.source.charCodeAt(this.index);
      if (this.source[this.index] === "}") {
        this.index++;
        this._token = this.source.slice(start, this.index);
        this._type = 7;
        return;
      }
      if (code > 126 || code < 32) {
        throw new Error(`lexer error at position ${this.index}: invalid character in annotation`);
      }
      this.index++;
    }
    throw new Error(`lexer error at position ${start}: unterminated annotation`);
  }
  readSignedNumber() {
    const start = this.index;
    this.index++;
    if (this.index >= this.source.length || !isDigit(this.source[this.index])) {
      throw new Error(`lexer error at position ${start}: sign must be followed by a digit`);
    }
    while (this.index < this.source.length && isDigit(this.source[this.index])) {
      this.index++;
    }
    this._token = this.source.slice(start, this.index);
    this._type = 1;
  }
  readGeneralToken() {
    const start = this.index;
    let hasNonDigit = false;
    let inBracket = false;
    while (this.index < this.source.length) {
      const ch = this.source[this.index];
      if (inBracket) {
        if (ch === "]") {
          this.index++;
          inBracket = false;
          continue;
        }
        this.index++;
        continue;
      }
      if (ch === "[") {
        if (this.index > start) {
          break;
        }
        inBracket = true;
        hasNonDigit = true;
        this.index++;
        continue;
      }
      if (isDigit(ch)) {
        if (hasNonDigit) {
          break;
        }
        this.index++;
        continue;
      }
      if (isSymbolChar(ch)) {
        hasNonDigit = true;
        this.index++;
        continue;
      }
      break;
    }
    if (inBracket) {
      throw new Error(`lexer error at position ${start}: unterminated bracket`);
    }
    if (this.index === start) {
      throw new Error(
        `lexer error at position ${this.index}: unexpected character '${this.source[this.index]}'`
      );
    }
    this._token = this.source.slice(start, this.index);
    this._type = hasNonDigit ? 2 : 1;
  }
  getToken() {
    return this._token;
  }
  getType() {
    return this._type;
  }
  finished() {
    return this.index >= this.source.length && this._type === 0;
  }
  getTokenAsInt() {
    const v2 = parseInt(this._token, 10);
    if (isNaN(v2)) {
      throw new Error(`lexer error: token "${this._token}" is not a valid integer`);
    }
    return v2;
  }
};
var Parser = class {
  model;
  /** Prefixes sorted longest-code-first for deterministic longest-match. */
  sortedPrefixes;
  constructor(model) {
    this.model = model;
    this.sortedPrefixes = [...model.prefixes].sort((a, b2) => b2.code.length - a.code.length);
  }
  parse(code) {
    if (code === "") {
      throw new Error("UCUM expression is empty");
    }
    const lex = new Lexer(code);
    const t = this.parseTerm(lex);
    if (!lex.finished()) {
      throw new Error(`parse "${code}": unexpected token "${lex.getToken()}" at end of expression`);
    }
    return t;
  }
  parseCompOrAnnotation(lex) {
    if (lex.getType() === 7) {
      lex.consume();
      return { kind: "factor", value: 1 };
    }
    const comp = this.parseComp(lex);
    if (lex.getType() === 7) {
      lex.consume();
    }
    return comp;
  }
  /**
   * parseTerm parses:
   *   term = "/" compOrAnnotation [ ("/" | ".") compOrAnnotation ]*
   *        | compOrAnnotation [ ("/" | ".") compOrAnnotation ]*
   * Operators are left-associative: a/b/c = (a/b)/c.
   */
  parseTerm(lex) {
    let result;
    if (lex.getType() === 3) {
      lex.consume();
      const right = this.parseCompOrAnnotation(lex);
      result = {
        kind: "term",
        comp: { kind: "factor", value: 1 },
        op: 1,
        term: { kind: "term", comp: right, op: 0, term: null }
      };
    } else {
      const comp = this.parseCompOrAnnotation(lex);
      result = { kind: "term", comp, op: 0, term: null };
    }
    while (lex.getType() === 3 || lex.getType() === 4) {
      const op = lex.getType() === 3 ? 1 : 0;
      lex.consume();
      const right = this.parseCompOrAnnotation(lex);
      result = {
        kind: "term",
        comp: result,
        op,
        term: { kind: "term", comp: right, op: 0, term: null }
      };
    }
    return result;
  }
  parseComp(lex) {
    switch (lex.getType()) {
      case 1: {
        const n = lex.getTokenAsInt();
        lex.consume();
        return { kind: "factor", value: n };
      }
      case 2:
        return this.parseSymbol(lex);
      case 5: {
        lex.consume();
        const t = this.parseTerm(lex);
        if (lex.getType() !== 6) {
          throw new Error(`expected ')' but got ${lex.getType()}`);
        }
        lex.consume();
        return t;
      }
      case 0:
        throw new Error("unexpected end of expression");
      default:
        throw new Error(
          `unexpected token "${lex.getToken()}" (${lex.getType()})`
        );
    }
  }
  parseSymbol(lex) {
    const tok = lex.getToken();
    lex.consume();
    let bracket = "";
    if (lex.getType() === 2 && lex.getToken().length > 0 && lex.getToken()[0] === "[") {
      bracket = lex.getToken();
    }
    const withPrefix = this.resolveWithPrefix(lex, tok, bracket);
    if (withPrefix) return withPrefix;
    const exactPfx = this.resolveExactPrefixBracket(lex, tok, bracket);
    if (exactPfx) return exactPfx;
    const fullBracket = this.resolveFullWithBracket(lex, tok, bracket);
    if (fullBracket) return fullBracket;
    const u = this.model.getUnit(tok);
    if (u) {
      const exp2 = this.parseExponent(lex);
      return { kind: "symbol", unit: u, prefix: null, exponent: exp2 };
    }
    throw new Error(`unknown unit "${tok}"`);
  }
  resolveWithPrefix(lex, tok, bracket) {
    for (const pfx of this.sortedPrefixes) {
      if (!tok.startsWith(pfx.code) || pfx.code.length >= tok.length) {
        continue;
      }
      const remainder = tok.slice(pfx.code.length);
      if (bracket) {
        const u2 = this.model.getUnit(remainder + bracket);
        if (u2 && (u2.isMetric || u2.isBase || (remainder + bracket).startsWith("["))) {
          lex.consume();
          const exp2 = this.parseExponent(lex);
          return { kind: "symbol", unit: u2, prefix: pfx, exponent: exp2 };
        }
      }
      const u = this.model.getUnit(remainder);
      if (u && (u.isMetric || u.isBase)) {
        const exp2 = this.parseExponent(lex);
        return { kind: "symbol", unit: u, prefix: pfx, exponent: exp2 };
      }
    }
    return null;
  }
  resolveExactPrefixBracket(lex, tok, bracket) {
    if (!bracket) return null;
    for (const pfx of this.sortedPrefixes) {
      if (tok !== pfx.code) continue;
      const u = this.model.getUnit(bracket);
      if (u && (u.isMetric || u.isBase || bracket.startsWith("["))) {
        lex.consume();
        const exp2 = this.parseExponent(lex);
        return { kind: "symbol", unit: u, prefix: pfx, exponent: exp2 };
      }
    }
    return null;
  }
  resolveFullWithBracket(lex, tok, bracket) {
    if (!bracket) return null;
    const u = this.model.getUnit(tok + bracket);
    if (!u) return null;
    lex.consume();
    const exp2 = this.parseExponent(lex);
    return { kind: "symbol", unit: u, prefix: null, exponent: exp2 };
  }
  parseExponent(lex) {
    if (lex.getType() === 1) {
      const n = lex.getTokenAsInt();
      lex.consume();
      return n;
    }
    return 1;
  }
};
var OffsetHandler = class {
  constructor(unitCode, unitExpr, offset) {
    this.unitCode = unitCode;
    this.unitExpr = unitExpr;
    this.offset = offset;
  }
  code() {
    return this.unitCode;
  }
  units() {
    return this.unitExpr;
  }
  toCanonical(v2) {
    return v2 + this.offset;
  }
  fromCanonical(v2) {
    return v2 - this.offset;
  }
};
var AffineHandler = class {
  constructor(unitCode, unitExpr, scale, offset) {
    this.unitCode = unitCode;
    this.unitExpr = unitExpr;
    this.scale = scale;
    this.offset = offset;
  }
  code() {
    return this.unitCode;
  }
  units() {
    return this.unitExpr;
  }
  toCanonical(v2) {
    return (v2 + this.offset) * this.scale;
  }
  fromCanonical(v2) {
    return v2 / this.scale - this.offset;
  }
};
var LogHandler = class {
  constructor(unitCode, unitExpr, base, factor = 1, negate = false) {
    this.unitCode = unitCode;
    this.unitExpr = unitExpr;
    this.base = base;
    this.factor = factor;
    this.negate = negate;
    this.effectiveFactor = factor === 0 ? 1 : factor;
  }
  effectiveFactor;
  code() {
    return this.unitCode;
  }
  units() {
    return this.unitExpr;
  }
  toCanonical(v2) {
    if (this.negate) {
      return Math.pow(this.base, -v2 * this.effectiveFactor);
    }
    return Math.pow(this.base, v2 * this.effectiveFactor);
  }
  fromCanonical(v2) {
    if (this.negate) {
      return -Math.log(v2) / (Math.log(this.base) * this.effectiveFactor);
    }
    return Math.log(v2) / (Math.log(this.base) * this.effectiveFactor);
  }
};
var TanHandler = class {
  constructor(unitCode, unitExpr, factor) {
    this.unitCode = unitCode;
    this.unitExpr = unitExpr;
    this.factor = factor;
  }
  code() {
    return this.unitCode;
  }
  units() {
    return this.unitExpr;
  }
  toCanonical(v2) {
    return Math.atan(v2 / this.factor);
  }
  fromCanonical(v2) {
    return Math.tan(v2) * this.factor;
  }
};
var SqrtHandler = class {
  constructor(unitCode, unitExpr) {
    this.unitCode = unitCode;
    this.unitExpr = unitExpr;
  }
  code() {
    return this.unitCode;
  }
  units() {
    return this.unitExpr;
  }
  toCanonical(v2) {
    return v2 * v2;
  }
  fromCanonical(v2) {
    return Math.sqrt(v2);
  }
};
var SPECIAL_HANDLERS = /* @__PURE__ */ new Map([
  // Temperature (offset units)
  ["Cel", new OffsetHandler("Cel", "K", 273.15)],
  ["[degF]", new AffineHandler("[degF]", "K", 5 / 9, 459.67)],
  ["[degRe]", new AffineHandler("[degRe]", "K", 5 / 4, 273.15)],
  // Logarithmic
  ["[pH]", new LogHandler("[pH]", "mol/l", 10, 1, true)],
  ["Np", new LogHandler("Np", "1", Math.E)],
  ["B", new LogHandler("B", "1", 10)],
  ["B[SPL]", new LogHandler("B[SPL]", "10*-5.Pa", 10, 2)],
  ["B[V]", new LogHandler("B[V]", "V", 10, 2)],
  ["B[mV]", new LogHandler("B[mV]", "mV", 10, 2)],
  ["B[uV]", new LogHandler("B[uV]", "uV", 10, 2)],
  ["B[10.nV]", new LogHandler("B[10.nV]", "10*-9.V", 10, 2)],
  ["B[W]", new LogHandler("B[W]", "W", 10)],
  ["B[kW]", new LogHandler("B[kW]", "kW", 10)],
  ["bit_s", new LogHandler("bit_s", "1", 2)],
  // Trigonometric
  ["[p'diop]", new TanHandler("[p'diop]", "rad", 100)],
  ["%[slope]", new TanHandler("%[slope]", "deg", 100)],
  // Power
  ["[m/s2/Hz^(1/2)]", new SqrtHandler("[m/s2/Hz^(1/2)]", "m2/s4/Hz")],
  // Homeopathic
  ["[hp'_X]", new LogHandler("[hp'_X]", "1", 10, 1, true)],
  ["[hp'_C]", new LogHandler("[hp'_C]", "1", 100, 1, true)],
  ["[hp'_M]", new LogHandler("[hp'_M]", "1", 1e3, 1, true)],
  ["[hp'_Q]", new LogHandler("[hp'_Q]", "1", 5e4, 1, true)]
]);
var UcumService = class {
  model;
  parser;
  cache = /* @__PURE__ */ new Map();
  constructor(model) {
    this.model = model ?? buildModel(PREFIXES, BASE_UNITS, DEFINED_UNITS);
    this.parser = new Parser(this.model);
  }
  /** Parse a UCUM code, caching the result. */
  parseCached(code) {
    const cached = this.cache.get(code);
    if (cached) return cached;
    const t = this.parser.parse(code);
    this.cache.set(code, t);
    return t;
  }
  /**
   * Validates a UCUM unit code expression.
   * @param code - A UCUM unit code string (e.g. 'mg/dL', 'Cel', 'km/h')
   * @throws {UcumValidationError} If the code is not a valid UCUM expression
   */
  validate(code) {
    try {
      this.parseCached(code);
    } catch (err) {
      throw new UcumValidationError(code, err.message);
    }
  }
  /**
   * Returns the canonical (base-unit) form of a value+code pair.
   * @param value - The numeric magnitude
   * @param code - A valid UCUM unit code string
   * @returns A `Pair` with the value expressed in base units and the composed base-unit code
   * @throws {UcumValidationError} If the code cannot be parsed
   */
  canonical(value, code) {
    const can = this.getCanonical(code);
    const v2 = value * can.value.toNumber();
    const units = composeCanonicalUnits(can);
    return { value: v2, code: units };
  }
  /**
   * Converts a numeric value from one UCUM unit to another.
   * @param value - The numeric magnitude in the source unit
   * @param from - Source UCUM unit code (e.g. 'mg')
   * @param to - Target UCUM unit code (e.g. 'g')
   * @returns The converted numeric value in the target unit
   * @throws {UcumConversionError} If either unit is invalid or the units are not comparable
   */
  convert(value, from, to) {
    let srcTerm;
    let dstTerm;
    try {
      srcTerm = this.parseCached(from);
    } catch (err) {
      throw new UcumConversionError(from, to, err.message);
    }
    try {
      dstTerm = this.parseCached(to);
    } catch (err) {
      throw new UcumConversionError(from, to, err.message);
    }
    let srcCan;
    let dstCan;
    try {
      srcCan = this.getCanonical(from);
    } catch (err) {
      throw new UcumConversionError(from, to, err.message);
    }
    try {
      dstCan = this.getCanonical(to);
    } catch (err) {
      throw new UcumConversionError(from, to, err.message);
    }
    const srcUnits = composeCanonicalUnits(srcCan);
    const dstUnits = composeCanonicalUnits(dstCan);
    if (srcUnits !== dstUnits) {
      throw new UcumConversionError(from, to, `units are not comparable: ${srcUnits} vs ${dstUnits}`);
    }
    let result = value;
    const srcHandler = this.specialHandlerForTerm(srcTerm);
    if (srcHandler) {
      result = srcHandler.toCanonical(result);
    }
    result = result * srcCan.value.toNumber() / dstCan.value.toNumber();
    const dstHandler = this.specialHandlerForTerm(dstTerm);
    if (dstHandler) {
      result = dstHandler.fromCanonical(result);
    }
    return result;
  }
  /**
   * Returns true if the two unit codes resolve to the same canonical base units.
   * @param code1 - First UCUM unit code
   * @param code2 - Second UCUM unit code
   * @returns `true` if both codes are dimensionally equivalent
   */
  isComparable(code1, code2) {
    const can1 = this.getCanonical(code1);
    const can2 = this.getCanonical(code2);
    return composeCanonicalUnits(can1) === composeCanonicalUnits(can2);
  }
  /** Multiply two value/unit pairs, composing units in their original form. */
  multiply(v1, v2) {
    const val = v1.value * v2.value;
    const code = this.composeUnits(v1.code, v2.code, 1);
    return { value: val, code };
  }
  /** Divide two value/unit pairs, composing units in their original form. */
  divide(v1, v2) {
    const val = v1.value / v2.value;
    const code = this.composeUnits(v1.code, v2.code, -1);
    return { value: val, code };
  }
  /**
   * Compose two unit codes by merging their symbol exponents.
   * sign=1 for multiply, sign=-1 for divide.
   * Returns the composed UCUM code (e.g. cm.cm → cm2, g/cm3 / g/cm3 → 1).
   */
  composeUnits(code1, code2, sign2) {
    const syms1 = this.flattenTermSymbols(this.parseCached(code1), 1);
    const syms2 = this.flattenTermSymbols(this.parseCached(code2), sign2);
    const map = /* @__PURE__ */ new Map();
    for (const s of [...syms1, ...syms2]) {
      const key = s.prefixCode + s.unitCode;
      const existing = map.get(key);
      if (existing) {
        existing.exponent += s.exponent;
      } else {
        map.set(key, { ...s });
      }
    }
    const parts = [];
    for (const entry of map.values()) {
      if (entry.exponent === 0) continue;
      let s = entry.prefixCode + entry.unitCode;
      if (entry.exponent !== 1) s += String(entry.exponent);
      parts.push(s);
    }
    if (parts.length === 0) return "1";
    parts.sort();
    return parts.join(".");
  }
  /**
   * Flatten a parsed Term into a list of (prefixCode, unitCode, exponent) tuples.
   * The outerSign is applied to all exponents (1 for as-is, -1 for inversion).
   */
  flattenTermSymbols(t, outerSign) {
    if (!t) return [];
    const result = [];
    this.collectSymbols(t, outerSign, result);
    return result;
  }
  collectSymbols(t, sign2, out) {
    this.collectComponentSymbols(t.comp, sign2, out);
    if (t.term) {
      const rhsSign = t.op === 1 ? -sign2 : sign2;
      this.collectSymbols(t.term, rhsSign, out);
    }
  }
  collectComponentSymbols(c2, sign2, out) {
    switch (c2.kind) {
      case "symbol": {
        const prefixCode = c2.prefix ? c2.prefix.code : "";
        const unitCode = c2.unit.code;
        out.push({ prefixCode, unitCode, exponent: c2.exponent * sign2 });
        break;
      }
      case "term":
        this.collectSymbols(c2, sign2, out);
        break;
    }
  }
  /** Compute the canonical form of a UCUM code. */
  getCanonical(code) {
    const t = this.parseCached(code);
    return this.canonicalizeTerm(t);
  }
  canonicalizeTerm(t) {
    if (!t) {
      return { value: new Decimal(1), units: [] };
    }
    const left = this.canonicalizeComponent(t.comp);
    if (!t.term) {
      return left;
    }
    const right = this.canonicalizeTerm(t.term);
    if (t.op === 1) {
      return divideCanonicals(left, right);
    }
    return multiplyCanonicals(left, right);
  }
  canonicalizeComponent(c2) {
    switch (c2.kind) {
      case "factor":
        return { value: new Decimal(c2.value), units: [] };
      case "symbol":
        return this.canonicalizeSymbol(c2);
      case "term":
        return this.canonicalizeTerm(c2);
      default:
        throw new Error(`unexpected component type: ${c2.kind}`);
    }
  }
  canonicalizeSymbol(sym) {
    const u = sym.unit;
    let prefixVal = new Decimal(1);
    if (sym.prefix) {
      prefixVal = sym.prefix.value;
    }
    if (u.isBase) {
      const bu = this.findBaseUnit(u.code);
      if (!bu) {
        throw new Error(`base unit "${u.code}" not found`);
      }
      const val = prefixVal.pow(sym.exponent);
      return {
        value: val,
        units: [{ base: bu, exponent: sym.exponent }]
      };
    }
    if (!u.value) {
      throw new Error(`unit "${u.code}" has no value definition`);
    }
    let unitExpr = u.value.unit;
    let unitValue = u.value.value;
    if (u.isSpecial) {
      const h = SPECIAL_HANDLERS.get(u.code);
      if (!h) {
        throw new Error(`no handler for special unit "${u.code}"`);
      }
      unitExpr = h.units();
      unitValue = new Decimal(1);
    }
    if (!unitExpr || unitExpr === "1") {
      const val = prefixVal.mul(unitValue).pow(sym.exponent);
      return { value: val, units: [] };
    }
    const inner = this.parseCached(unitExpr);
    const can = this.canonicalizeTerm(inner);
    can.value = prefixVal.mul(unitValue).mul(can.value);
    if (sym.exponent !== 1) {
      can.value = can.value.pow(sym.exponent);
      for (const cu2 of can.units) {
        cu2.exponent *= sym.exponent;
      }
    }
    return can;
  }
  findBaseUnit(code) {
    return this.model.baseUnits.find((bu) => bu.code === code);
  }
  /**
   * Returns unit suggestions whose code starts with or whose name contains the given prefix.
   * @param prefix - Search string to match against unit codes and names
   * @param limit - Maximum number of suggestions to return (default: 20)
   * @returns Array of matching `{ code, name }` objects
   */
  suggest(prefix, limit = 20) {
    const lower = prefix.toLowerCase();
    const seen = /* @__PURE__ */ new Set();
    const results = [];
    const addIfMatch = (code, name) => {
      if (results.length >= limit) return;
      if (seen.has(code)) return;
      if (code.toLowerCase().startsWith(lower) || name.toLowerCase().includes(lower)) {
        seen.add(code);
        results.push({ code, name });
      }
    };
    for (const unit of this.model.definedUnits) {
      addIfMatch(unit.code, unit.name);
    }
    for (const base of this.model.baseUnits) {
      addIfMatch(base.code, base.name);
    }
    for (const pfx of this.model.prefixes) {
      if (results.length >= limit) break;
      for (const unit of this.model.definedUnits) {
        if (!unit.isMetric) continue;
        if (results.length >= limit) break;
        const compoundCode = pfx.code + unit.code;
        const compoundName = pfx.name + unit.name;
        addIfMatch(compoundCode, compoundName);
      }
      for (const base of this.model.baseUnits) {
        if (results.length >= limit) break;
        const compoundCode = pfx.code + base.code;
        const compoundName = pfx.name + base.name;
        addIfMatch(compoundCode, compoundName);
      }
    }
    return results;
  }
  /**
   * Returns a human-readable description of a UCUM unit expression.
   * @param code - A valid UCUM unit code string (e.g. 'mg/dL')
   * @returns A human-readable string (e.g. 'milligram per deciliter')
   * @throws {UcumValidationError} If the code cannot be parsed
   */
  analyze(code) {
    const t = this.parseCached(code);
    return this.analyzeTermHuman(t);
  }
  analyzeTermHuman(t) {
    const parts = [];
    this.analyzeTermTo(t, parts);
    return parts.join("");
  }
  analyzeTermTo(t, parts) {
    this.analyzeComponentHuman(t.comp, parts);
    if (t.term !== null) {
      parts.push(operatorToString(t.op));
      this.analyzeTermTo(t.term, parts);
    }
  }
  analyzeComponentHuman(comp, parts) {
    if (comp.kind === "factor") {
      parts.push(String(comp.value));
    } else if (comp.kind === "symbol") {
      if (comp.prefix !== null) parts.push(comp.prefix.name);
      parts.push(comp.unit.name);
      if (comp.exponent !== 1) parts.push(String(comp.exponent));
    } else {
      this.analyzeTermTo(comp, parts);
    }
  }
  /**
   * Returns a SpecialHandler if the term is a single symbol whose unit is
   * special (no operators, no exponents other than 1).
   */
  specialHandlerForTerm(t) {
    if (t.term !== null) return null;
    if (t.comp.kind !== "symbol") return null;
    const sym = t.comp;
    if (!sym.unit.isSpecial) return null;
    if (sym.exponent !== 1) return null;
    return SPECIAL_HANDLERS.get(sym.unit.code) ?? null;
  }
};
function createUcumService() {
  return new UcumService();
}
export {
  Decimal,
  createUcumService,
  $h as evalFhirPath,
  kr as getCodeBySystem,
  median
};
