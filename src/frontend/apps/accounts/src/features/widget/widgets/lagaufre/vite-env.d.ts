/// <reference types="vite/types/importMeta.d.ts" />

declare module "*?raw" {
  const content: string;
  export default content;
}

declare module "*?inline" {
  const content: string;
  export default content;
}

declare module "virtual:gaufre-tokens" {
  const css: string;
  export default css;
}
