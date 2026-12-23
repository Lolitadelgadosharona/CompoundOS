// Finds the text a page can show, so a test can check that all of it is translated.
import ts from "typescript";

const TEXT_PROPS = new Set(["aria-label", "placeholder", "title", "alt", "label"]);
const CODE_PROPS = new Set([
  "className", "id", "href", "key", "type", "name", "value", "role", "method", "htmlFor", "autoComplete", "pattern",
  "aria-labelledby", "aria-describedby", "aria-current", "aria-live", "inputMode", "step", "min", "max", "rel", "d",
  "viewBox", "textAnchor", "translate", "lang", "scope",
]);

/** Text as people see it: JSX collapses line breaks between words. */
function jsxText(raw: string) {
  const lines = raw.split(/\r\n|\n|\r/);
  return lines
    .map((line, i) => {
      let part = line.replace(/\t/g, " ");
      if (i > 0) part = part.replace(/^ +/, "");
      if (i < lines.length - 1) part = part.replace(/ +$/, "");
      return part;
    })
    .filter(Boolean)
    .join(" ")
    .replace(/&amp;/g, "&").replace(/&quot;/g, '"').replace(/&nbsp;/g, " ").replace(/&(apos|#39);/g, "'")
    .replace(/&ldquo;/g, "“").replace(/&rdquo;/g, "”").replace(/&rsquo;/g, "’").replace(/&hellip;/g, "…").replace(/&larr;/g, "←").replace(/&rarr;/g, "→");
}

const hasJsx = (node: ts.Node): boolean =>
  ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node) || ts.isJsxFragment(node) || !!ts.forEachChild(node, (c) => hasJsx(c) || undefined);

const looksLikeProse = (s: string) => /[A-Za-z]{2}/.test(s) && (/^[A-Z“]/.test(s.trim()) || / [a-z]/.test(s.trim()));

export function extract(file: string, source: string): string[] {
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const found = new Set<string>();
  const add = (s: string) => {
    const text = s.trim();
    if (/[A-Za-z]{2}/.test(text.replace(/\{\}/g, ""))) found.add(text);
  };
  const template = (node: ts.TemplateExpression) =>
    node.head.text + node.templateSpans.map((s) => "{}" + s.literal.text).join("");
  const run = (children: readonly ts.JsxChild[]) => {
    let current = "";
    const flush = () => { add(current); current = ""; };
    for (const child of children) {
      if (ts.isJsxText(child)) current += jsxText(child.text);
      else if (ts.isJsxExpression(child)) {
        const e = child.expression;
        if (!e) continue;
        if (ts.isStringLiteralLike(e)) current += e.text;
        else if (ts.isTemplateExpression(e)) current += template(e);
        else if (hasJsx(e) || (ts.isBinaryExpression(e) && e.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken)) flush();
        else current += "{}";
      } else flush();
    }
    flush();
  };
  const visit = (node: ts.Node) => {
    if (ts.isImportDeclaration(node) || ts.isTypeNode(node) || ts.isTypeAliasDeclaration(node) || ts.isInterfaceDeclaration(node)) return;
    if (ts.isJsxElement(node) || ts.isJsxFragment(node)) run(node.children);
    if (ts.isJsxAttribute(node)) {
      const name = node.name.getText(tree);
      if (CODE_PROPS.has(name) || name.startsWith("data-")) {
        if (name === "className" || name === "href") return;
      } else if (node.initializer && ts.isStringLiteral(node.initializer) && (TEXT_PROPS.has(name) || looksLikeProse(node.initializer.text))) {
        add(node.initializer.text);
      }
      if (node.initializer && ts.isStringLiteral(node.initializer)) return;
      if (CODE_PROPS.has(name)) return;
    }
    if (ts.isStringLiteralLike(node) && !ts.isJsxAttribute(node.parent) && !ts.isPropertyAssignment(node.parent.parent ?? node) && looksLikeProse(node.text)) add(node.text);
    else if (ts.isStringLiteralLike(node) && looksLikeProse(node.text)) add(node.text);
    if (ts.isTemplateExpression(node) && looksLikeProse(template(node))) add(template(node));
    ts.forEachChild(node, visit);
  };
  visit(tree);
  return [...found];
}
