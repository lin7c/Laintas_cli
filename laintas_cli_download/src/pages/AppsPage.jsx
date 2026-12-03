import AppsSection from '../components/AppsSection';
import SiteFooter from '../components/SiteFooter';

export default function AppsPage() {
  return (
    <main id="main-content" tabIndex={-1} className="product-page">
      <AppsSection standalone />
      <SiteFooter compact />
    </main>
  );
}
