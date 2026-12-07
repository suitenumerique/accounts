import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { defineConfig, type Plugin } from 'vite';

const root = path.dirname(fileURLToPath(import.meta.url));
const widgetDir = path.resolve(root, 'src/features/widget/widgets/lagaufre');
const logosDir = path.resolve(widgetDir, 'logos');
const tokensFile = path.resolve(root, 'src/styles/cunningham-tokens.css');

const VIRTUAL_TOKENS = 'virtual:gaufre-tokens';
const VAR_REFERENCE = /var\((--[\w-]+)/g;

const references = (css: string) => [...css.matchAll(VAR_REFERENCE)].map((match) => match[1]);

// Keeps only the Cunningham variables the widget uses (directly or through other
// variables), for every theme, scoped to the shadow host.
const gaufreTokens = (): Plugin => ({
  name: 'gaufre-tokens',
  resolveId: (id) => (id === VIRTUAL_TOKENS ? `\0${VIRTUAL_TOKENS}` : null),
  load(id) {
    if (id !== `\0${VIRTUAL_TOKENS}`) return null;

    const sources = [
      path.resolve(widgetDir, 'styles.css'),
      ...fs.readdirSync(logosDir).map((file) => path.resolve(logosDir, file)),
    ];
    for (const file of [tokensFile, ...sources]) this.addWatchFile(file);

    const themes = [...fs.readFileSync(tokensFile, 'utf8').matchAll(/([^{}]+)\{([^}]*)\}/g)].map(
      ([, selector, body]) => ({
        selector: selector.trim(),
        variables: new Map(
          [...body.matchAll(/(--[\w-]+):\s*([^;]+);/g)].map(([, name, value]) => [name, value.trim()]),
        ),
      }),
    );

    const used = new Set<string>();
    const queue = sources.flatMap((file) => references(fs.readFileSync(file, 'utf8')));
    while (queue.length > 0) {
      const name = queue.pop()!;
      if (used.has(name)) continue;
      used.add(name);
      for (const { variables } of themes) {
        const value = variables.get(name);
        if (value) queue.push(...references(value));
      }
    }

    const css = themes
      .map(({ selector, variables }) => {
        const host =
          selector === ':root'
            ? ':host'
            : `:host([data-theme="${selector.replace('.cunningham-theme--', '')}"])`;
        const declarations = [...variables]
          .filter(([name]) => used.has(name))
          .map(([name, value]) => `${name}:${value}`);
        return `${host}{${declarations.join(';')}}`;
      })
      .join('\n');

    return `export default ${JSON.stringify(css)};`;
  },
});

export default defineConfig({
  publicDir: false,
  plugins: [gaufreTokens()],
  build: {
    outDir: path.resolve(root, 'public/widgets'),
    emptyOutDir: false,
    sourcemap: false,
    minify: 'esbuild',
    target: 'es2020',
    lib: {
      entry: path.resolve(widgetDir, 'main.ts'),
      name: 'LasuiteGaufre',
      formats: ['iife'],
      fileName: () => 'lagaufre.js',
    },
  },
});
