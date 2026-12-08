import type { ComponentType } from 'react';

import { AssistantLogo } from '@/components/Logo/logos/AssistantLogo';
import { DocsLogo } from '@/components/Logo/logos/DocsLogo';
import { FichiersLogo } from '@/components/Logo/logos/FichiersLogo';
import { GristLogo } from '@/components/Logo/logos/GristLogo';
import { MessagerieLogo } from '@/components/Logo/logos/MessagerieLogo';
import { ProjetsLogo } from '@/components/Logo/logos/ProjetsLogo';
import { RegieLogo } from '@/components/Logo/logos/RegieLogo';
import { TchapLogo } from '@/components/Logo/logos/TchapLogo';
import { TranscriptsLogo } from '@/components/Logo/logos/TranscriptsLogo';
import { VisioLogo } from '@/components/Logo/logos/VisioLogo';
import type { ProductId } from '@/features/product/products';

type ProductLogoProps = {
  className?: string;
  productId: ProductId;
};

const PRODUCT_LOGOS: Record<ProductId, ComponentType<{ className?: string }>> = {
  assistant: AssistantLogo,
  docs: DocsLogo,
  fichiers: FichiersLogo,
  grist: GristLogo,
  messagerie: MessagerieLogo,
  projets: ProjetsLogo,
  regie: RegieLogo,
  tchap: TchapLogo,
  transcripts: TranscriptsLogo,
  visio: VisioLogo,
};

export const ProductLogo = ({ className, productId }: ProductLogoProps) => {
  const Logo = PRODUCT_LOGOS[productId];
  return <Logo className={className} />;
};
