export type WidgetService = {
  name: string;
  url: string;
  logo: string;
  accessibleName?: string;
};

export const services: WidgetService[] = [
  {
    name: 'Tchap',
    url: 'https://lasuite.numerique.gouv.fr/produits/tchap',
    logo: 'tchap',
  },
  {
    name: 'Docs',
    url: 'https://docs.numerique.gouv.fr/',
    logo: 'docs',
  },
  {
    name: 'Visio',
    url: 'https://visio.numerique.gouv.fr/',
    logo: 'visio',
  },
  {
    name: 'Fichiers',
    url: 'https://fichiers.numerique.gouv.fr/',
    logo: 'fichiers',
  },
  {
    name: 'Grist',
    url: 'https://grist.numerique.gouv.fr/',
    logo: 'grist',
  },
  {
    name: 'Fr. Transfert',
    accessibleName: 'Fr. Transfert (France Transfert)',
    url: 'https://francetransfert.numerique.gouv.fr/',
    logo: 'france-transfert',
  },
  {
    name: 'Transcripts',
    url: 'https://transcripts.numerique.gouv.fr/',
    logo: 'transcripts',
  },
  {
    name: 'Démarche',
    url: 'https://demarche.numerique.gouv.fr/',
    logo: 'demarches',
  },
  {
    name: 'Assistant',
    url: 'https://assistant.numerique.gouv.fr/',
    logo: 'assistant',
  },
];
