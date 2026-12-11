import { Github, Heart } from 'lucide-react';

export const LAYERPAL_REPO_URL = 'https://github.com/pcamp96/layerpal';
export const BAMBUDDY_REPO_URL = 'https://github.com/maziggy/bambuddy';
const LINK_BUTTON =
  'flex items-center gap-2 px-3 py-2 rounded-lg bg-bambu-dark-tertiary text-bambu-gray-light hover:text-white text-sm font-medium whitespace-nowrap transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-bambu-green';
const BAMBUDDY_SPONSORS_URL = 'https://bambuddy.cool/sponsors.html?from=layerpal';

/**
 * Credits and source link for the fork. LayerPal is AGPL-3.0, so anyone using
 * it over the network gets a link to the exact source here (AGPL §13), and
 * Bambuddy, the project it is built on, gets its credit and a way to support it.
 *
 * The copy is written out rather than run through i18n on purpose: the i18n
 * layer renames "Bambuddy" to "LayerPal" in every string, and this is the one
 * place the upstream name has to survive.
 */
export function AboutLayerPal() {
  return (
    <div className="mb-4 lg:mb-6 rounded-xl border border-bambu-dark-tertiary bg-bambu-dark-secondary">
      <div className="flex flex-col md:flex-row items-start md:items-center gap-4 p-4 md:p-5">
        <img src="/img/favicon-32x32.png" alt="" width={32} height={32} className="w-8 h-8 shrink-0" />
        <div className="flex-1 min-w-0">
          <p className="text-base font-semibold text-white">LayerPal, built on Bambuddy</p>
          <p className="text-sm text-bambu-gray mt-0.5">
            LayerPal is a free, open-source fork of{' '}
            <a
              href={BAMBUDDY_REPO_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="text-bambu-gray-light underline decoration-bambu-gray/50 underline-offset-2 hover:text-white"
            >
              Bambuddy
            </a>{' '}
            by maziggy, extended to printers from other brands. Both are licensed under the AGPL-3.0.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 self-start md:self-auto">
          <a
            href={LAYERPAL_REPO_URL}
            target="_blank"
            rel="noopener noreferrer"
            className={LINK_BUTTON}
          >
            <Github className="w-4 h-4" />
            Source code
          </a>
          <a
            href={BAMBUDDY_SPONSORS_URL}
            target="_blank"
            rel="noopener noreferrer"
            className={LINK_BUTTON}
          >
            <Heart className="w-4 h-4" />
            Support Bambuddy
          </a>
        </div>
      </div>
    </div>
  );
}
