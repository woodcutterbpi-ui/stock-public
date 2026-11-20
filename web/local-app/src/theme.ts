import type { ThemeConfigData } from './types';

export function parentMapOf(data: Pick<ThemeConfigData, 'aliases' | 'parent_map'> | null): Record<string, string> {
  if (!data) return {};
  const names = data.aliases || {};
  const raw = data.parent_map || {};
  const result: Record<string, string> = {};
  Object.keys(raw).forEach((child) => {
    const parent = raw[child];
    if (names[child] && names[parent] && child !== parent) result[child] = parent;
  });
  return result;
}

export function orderThemes(names: string[], parents: Record<string, string>): string[] {
  const ordered: string[] = [];
  const added = new Set<string>();
  names.forEach((name) => {
    if (parents[name] || added.has(name)) return;
    ordered.push(name);
    added.add(name);
    names.forEach((child) => {
      if (parents[child] === name && !added.has(child)) {
        ordered.push(child);
        added.add(child);
      }
    });
  });
  names.forEach((name) => {
    if (added.has(name)) return;
    ordered.push(name);
    added.add(name);
  });
  return ordered;
}

export function themeNameMatches(alias: string, theme: string): boolean {
  return alias.trim().toLowerCase() === theme.trim().toLowerCase();
}

export function editableAliases(data: ThemeConfigData | null, theme: string): string[] {
  const aliases = (data && data.aliases && data.aliases[theme]) || [];
  return aliases.filter((alias) => !themeNameMatches(alias, theme));
}

export function topLevelThemes(data: ThemeConfigData | null): string[] {
  const names = Object.keys((data && data.aliases) || {});
  const parents = parentMapOf(data);
  return names.filter((name) => !parents[name]);
}

export function mapRows(mapping: Record<string, string[]> | null | undefined) {
  return Object.keys(mapping || {})
    .sort((a, b) => a.localeCompare(b, 'zh-CN'))
    .map((stock) => ({ stock, themes: mapping?.[stock] || [] }));
}
