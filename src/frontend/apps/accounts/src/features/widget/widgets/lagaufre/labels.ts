type Labels = {
  title: string;
  newWindowSuffix: string;
};

const LABELS: Record<string, Labels> = {
  fr: {
    title: 'Services de la Suite numérique',
    newWindowSuffix: ' (nouvelle fenêtre)',
  },
  en: {
    title: 'Digital LaSuite services',
    newWindowSuffix: ' (new window)',
  },
  de: {
    title: 'Digitale LaSuite-Dienste',
    newWindowSuffix: ' (neues Fenster)',
  },
  nl: {
    title: 'Digitale LaSuite-diensten',
    newWindowSuffix: ' (nieuw venster)',
  },
};

export const labelsFor = (locale?: string): Labels =>
  LABELS[(locale || 'fr').toLowerCase().split('-')[0]] ?? LABELS.fr;
