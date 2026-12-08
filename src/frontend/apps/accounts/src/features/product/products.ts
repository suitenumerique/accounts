export const PRODUCTS = {
  assistant: {
    label: 'Assistant',
  },
  docs: {
    label: 'Docs',
  },
  fichiers: {
    label: 'Fichiers',
  },
  grist: {
    label: 'Grist',
  },
  messagerie: {
    label: 'Messagerie',
  },
  regie: {
    label: 'Régie',
  },
  tchap: {
    label: 'Tchap',
  },
  transcripts: {
    label: 'Transcripts',
  },
  visio: {
    label: 'Visio',
  },
  projets: {
    label: 'Projets',
  },
} as const;

export type ProductId = keyof typeof PRODUCTS;

export const isProductId = (value: string): value is ProductId =>
  value in PRODUCTS;

export const getProduct = (productId?: string | null) => {
  if (!productId || !isProductId(productId)) {
    return undefined;
  }

  return PRODUCTS[productId];
};
