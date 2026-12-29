function parsePom(content: string): Document | null {
  const doc = new DOMParser().parseFromString(content, 'text/xml');
  if (doc.getElementsByTagName('parsererror').length > 0) return null;
  return doc;
}

export function getRootModulePaths(pomContent: string): string[] {
  const doc = parsePom(pomContent);
  if (!doc) return [];
  return Array.from(doc.getElementsByTagName('module'))
    .map(m => m.textContent?.trim() ?? '')
    .filter(Boolean);
}

export function isBomOrParentModule(pomContent: string): boolean {
  const doc = parsePom(pomContent);
  if (!doc) return false;
  const packaging = doc.getElementsByTagName('packaging')[0]?.textContent?.trim();
  if (packaging !== 'pom') return false;
  const hasDependencyManagement = doc.getElementsByTagName('dependencyManagement').length > 0;
  const hasModules = doc.getElementsByTagName('modules').length > 0;
  return hasDependencyManagement || !hasModules;
}
