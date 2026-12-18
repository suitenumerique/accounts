type Labels = {
  title: string;
  newWindowSuffix: string;
};

const LABELS: Record<string, Labels> = {
  fr: {
    title: 'Services de LaSuite',
    newWindowSuffix: ' (nouvelle fenêtre)',
  },
  en: {
    title: 'LaSuite services',
    newWindowSuffix: ' (new window)',
  },
  de: {
    title: 'LaSuite-Dienste',
    newWindowSuffix: ' (neues Fenster)',
  },
  nl: {
    title: 'LaSuite-diensten',
    newWindowSuffix: ' (nieuw venster)',
  },
};

export const labelsFor = (locale?: string): Labels =>
  LABELS[(locale || 'fr').toLowerCase().split('-')[0]] ?? LABELS.fr;
