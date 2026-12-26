import { useState } from 'react'
import { Link, Outlet, useLocation } from 'react-router-dom'
import {
  AppBar, Avatar, Box, Divider, Drawer, IconButton, List, ListItemButton, ListItemIcon,
  ListItemText, Toolbar, Tooltip, Typography, useMediaQuery, useTheme,
} from '@mui/material'
import DashboardRoundedIcon from '@mui/icons-material/DashboardRounded'
import CampaignRoundedIcon from '@mui/icons-material/CampaignRounded'
import Groups2RoundedIcon from '@mui/icons-material/Groups2Rounded'
import FactCheckRoundedIcon from '@mui/icons-material/FactCheckRounded'
import HealthAndSafetyRoundedIcon from '@mui/icons-material/HealthAndSafetyRounded'
import MenuRoundedIcon from '@mui/icons-material/MenuRounded'
import NotificationsNoneRoundedIcon from '@mui/icons-material/NotificationsNoneRounded'
import SmartToyRoundedIcon from '@mui/icons-material/SmartToyRounded'
import { useLiveUpdates } from './LiveUpdates'

const drawerWidth = 252
const menu = [
  { label: 'Genel Bakış', path: '/', icon: <DashboardRoundedIcon /> },
  { label: 'Agent Komuta Merkezi', path: '/agent', icon: <SmartToyRoundedIcon /> },
  { label: 'Kampanyalar', path: '/kampanyalar', icon: <CampaignRoundedIcon /> },
  { label: 'Konuşmacılar', path: '/adaylar', icon: <Groups2RoundedIcon /> },
  { label: 'Onay Kuyruğu', path: '/onaylar', icon: <FactCheckRoundedIcon /> },
  { label: 'Entegrasyonlar', path: '/entegrasyonlar', icon: <HealthAndSafetyRoundedIcon /> },
]

export function AppShell() {
  const location = useLocation()
  const theme = useTheme()
  const desktop = useMediaQuery(theme.breakpoints.up('lg'))
  const [open, setOpen] = useState(false)
  const live = useLiveUpdates()

  const drawer = <Box sx={{ height: '100%', bgcolor: '#111C44', color: '#fff', px: 1.5 }}>
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, px: 1.25, height: 82 }}>
      <Box sx={{ width: 39, height: 39, bgcolor: 'secondary.main', borderRadius: '12px 12px 12px 4px', display: 'grid', placeItems: 'center', fontWeight: 900 }}>AI</Box>
      <Box><Typography fontWeight={800} lineHeight={1.15}>AI Summit 3</Typography><Typography variant="caption" sx={{ color: '#9AA6C7' }}>Speaker Operations</Typography></Box>
    </Box>
    <Divider sx={{ borderColor: 'rgba(255,255,255,.09)', mb: 1.5 }} />
    <Typography variant="overline" sx={{ color: '#7380A6', px: 2, letterSpacing: 1.4 }}>OPERASYON</Typography>
    <List sx={{ mt: .5 }}>
      {menu.map((item) => {
        const active = item.path === '/' ? location.pathname === '/' : location.pathname.startsWith(item.path)
        return <ListItemButton key={item.path} component={Link} to={item.path} onClick={() => setOpen(false)} selected={active} sx={{ mb: .5, borderRadius: 2.5, minHeight: 46, color: active ? '#fff' : '#AAB3CE', '&.Mui-selected': { bgcolor: 'rgba(255,255,255,.11)', '&:hover': { bgcolor: 'rgba(255,255,255,.14)' } }, '&:hover': { bgcolor: 'rgba(255,255,255,.06)' } }}>
          <ListItemIcon sx={{ minWidth: 39, color: active ? '#FF876D' : '#8793B6' }}>{item.icon}</ListItemIcon>
          <ListItemText primary={item.label} primaryTypographyProps={{ fontSize: 14, fontWeight: active ? 750 : 550 }} />
          {item.path === '/onaylar' && <Box sx={{ width: 7, height: 7, borderRadius: '50%', bgcolor: 'warning.main' }} />}
        </ListItemButton>
      })}
    </List>
    <Box sx={{ position: 'absolute', bottom: 18, left: 20, right: 20, p: 1.5, borderRadius: 2.5, bgcolor: 'rgba(255,255,255,.06)' }}>
      <Typography variant="caption" sx={{ color: '#8793B6' }}>AKTİF ETKİNLİK</Typography>
      <Typography variant="body2" fontWeight={750} sx={{ mt: .5 }}>AI Summit 3</Typography>
    </Box>
  </Box>

  return <Box sx={{ minHeight: '100vh' }}>
    <Drawer variant={desktop ? 'permanent' : 'temporary'} open={desktop || open} onClose={() => setOpen(false)} ModalProps={{ keepMounted: true }} sx={{ '& .MuiDrawer-paper': { width: drawerWidth, border: 0 } }}>{drawer}</Drawer>
    <AppBar elevation={0} color="inherit" position="fixed" sx={{ left: { lg: drawerWidth }, width: { lg: `calc(100% - ${drawerWidth}px)` }, bgcolor: 'rgba(245,247,251,.9)', backdropFilter: 'blur(14px)', borderBottom: '1px solid #E7EAF2' }}>
      <Toolbar sx={{ minHeight: '68px !important', px: { xs: 2, md: 3.5 } }}>
        {!desktop && <IconButton onClick={() => setOpen(true)} sx={{ mr: 1 }}><MenuRoundedIcon /></IconButton>}
        <Box sx={{ flexGrow: 1 }} />
        <Tooltip title={live.connected ? 'Canlı güncellemeler bağlı' : 'Polling ile güncelleniyor'}>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: .9, px: 1.3, py: .65, border: '1px solid #E2E6F0', bgcolor: '#fff', borderRadius: 5 }}>
            <Box className={live.connected ? 'live-dot' : undefined} sx={{ width: 7, height: 7, borderRadius: '50%', bgcolor: live.connected ? 'success.main' : 'warning.main' }} />
            <Typography variant="caption" color="text.secondary" fontWeight={700}>{live.connected ? 'Canlı' : '5 sn. yenileme'}</Typography>
          </Box>
        </Tooltip>
        <IconButton sx={{ ml: 1 }}><NotificationsNoneRoundedIcon /></IconButton>
        <Avatar sx={{ ml: .5, width: 35, height: 35, bgcolor: 'primary.main', fontSize: 13, fontWeight: 800 }}>AS</Avatar>
      </Toolbar>
    </AppBar>
    <Box component="main" sx={{ ml: { lg: `${drawerWidth}px` }, pt: '68px', minHeight: '100vh' }}>
      <Box sx={{ p: { xs: 2, sm: 3, xl: 4 }, maxWidth: 1600, mx: 'auto' }}><Outlet /></Box>
    </Box>
  </Box>
}
