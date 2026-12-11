import { describe, expect, it } from 'vitest';
import i18n, { brandPostProcessor } from '../../i18n';

const brand = (value: string) => (brandPostProcessor.process as (v: string) => string)(value);

describe('brand post-processor', () => {
  it('shows LayerPal where upstream strings say Bambuddy', () => {
    expect(brand('Bambuddy Login')).toBe('LayerPal Login');
    expect(brand('Welcome to BamBuddy!')).toBe('Welcome to LayerPal!');
  });

  it('leaves lowercase hostnames, env vars and paths alone', () => {
    expect(brand('http://bambuddy:8000 and bambuddy.cool')).toBe('http://bambuddy:8000 and bambuddy.cool');
    expect(brand('Set BAMBUDDY_LOCAL_LOGIN=true')).toBe('Set BAMBUDDY_LOCAL_LOGIN=true');
  });

  it('is applied by the app i18n instance', async () => {
    await i18n.changeLanguage('en');
    expect(i18n.t('login.title')).toBe('LayerPal Login');
  });
});
