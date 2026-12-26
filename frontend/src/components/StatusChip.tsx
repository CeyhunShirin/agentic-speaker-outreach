import { Chip, type ChipProps } from '@mui/material'

const colors: Record<string, ChipProps['color']> = {
  'OLUMLU': 'success', 'TAMAMLANDI': 'success', 'healthy': 'success', 'GÖNDERİLDİ': 'success',
  'OLUMSUZ': 'error', 'HATA': 'error', 'error': 'error', 'REDDEDİLDİ': 'error',
  'CEVAP BEKLENİYOR': 'warning', 'ONAY BEKLİYOR': 'warning', 'MANUEL İNCELEME': 'warning', 'warning': 'warning',
  'KISA LİSTE': 'primary', 'ENRICH EDİLDİ': 'primary', 'TASLAK HAZIR': 'primary',
}

const labels: Record<string, string> = {
  healthy: 'Bağlı', warning: 'Dikkat', error: 'Hata', unconfigured: 'Kurulum gerekli',
}

export function StatusChip({ value, size = 'small' }: { value?: string | null; size?: ChipProps['size'] }) {
  if (!value) return <Chip size={size} variant="outlined" label="—" />
  return <Chip size={size} color={colors[value] ?? 'default'} variant={colors[value] ? 'filled' : 'outlined'} label={labels[value] ?? value} />
}
