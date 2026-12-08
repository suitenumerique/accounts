import { getProduct, isProductId, type ProductId } from '@/features/product/products';
import { LaSuiteLogomark } from '@/components/Logo/LaSuiteLogomark';
import { ProductLogo } from '@/components/Logo/ProductLogo';

type LaSuiteLogoProps = {
  className?: string;
  product?: ProductId | string | null;
};

export const LaSuiteLogo = ({
  className = '',
  product: productId,
}: LaSuiteLogoProps) => {
  const product = getProduct(productId);
  const resolvedProductId =
    product && productId && isProductId(productId) ? productId : null;
  const isDefault = !resolvedProductId;

  return (
    <span
      className={`app-logo${isDefault ? ' app-logo--default' : ''} ${className}`.trim()}
      role="img"
      aria-label={product?.label ?? 'La Suite'}
    >
      {resolvedProductId ? (
        <ProductLogo
          className="app-logo__image"
          productId={resolvedProductId}
        />
      ) : (
        <LaSuiteLogomark className="app-logo__image" />
      )}
    </span>
  );
};
