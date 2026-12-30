import { useEffect, useState } from 'react';
import { Text } from '@astryxdesign/core/Text';
import { Theme } from '@astryxdesign/core/theme';
import { Icon } from '@astryxdesign/core/Icon';
import { Button } from '@astryxdesign/core/Button';
import { HStack, Stack, VStack } from '@astryxdesign/core/Stack';
import { SideNav, SideNavHeading, SideNavItem } from '@astryxdesign/core/SideNav';
import DrawingPage from './DrawingPage.jsx';
import ExcelPage from './ExcelPage.jsx';
import { PAGES, usePage } from './routes.js';
import { draftingTheme } from './themes/drafting/draftingTheme.js';
import { CompassIcon, CubeIcon, PanelIcon, TableIcon } from './icons.jsx';

const ICONS = { drawing: CubeIcon, excel: TableIcon };

/** App shell: the sidebar to move between the two pages, then the current page. */
export default function App() {
  const page = usePage();
  const [navHidden, setNavHidden] = useState(false);
  const [peek, setPeek] = useState(false); // a hidden sidebar shown over the page while the pointer is on it
  const [sheet, setSheet] = useState(null); // the drawing open on the Excel page, for the sidebar card
  useEffect(() => {
    document.title = `${PAGES.find((p) => p.key === page).label} · Drawing Studio`;
  }, [page]);

  return (
    <Theme theme={draftingTheme} mode="light">
      <HStack className="app" width="100%" gap={0}>
        {navHidden && (
          // A slim rail: hovering it reveals the sidebar over the page; the button (or the sidebar's own) pins it back.
          <Stack className="nav-edge" padding={3} onMouseEnter={() => setPeek(true)}>
            <Button size="sm" variant="ghost" isIconOnly icon={<Icon icon={PanelIcon} size="sm" />} label="Show sidebar"
              tooltip="Show sidebar" onClick={() => { setNavHidden(false); setPeek(false); }} />
          </Stack>
        )}
        {(!navHidden || peek) && (
          <Stack className={navHidden ? 'nav-peek' : 'nav-slot'} padding={0} onMouseLeave={() => setPeek(false)}>
            <SideNav
              header={
                <SideNavHeading
                  heading="Drawing Studio"
                  icon={<Icon icon={CompassIcon} size="md" />}
                  headingHref={PAGES[0].href}
                  headerEndContent={
                    <Button size="sm" variant="ghost" isIconOnly icon={<Icon icon={PanelIcon} size="sm" />}
                      label={navHidden ? 'Keep sidebar open' : 'Hide sidebar'} tooltip={navHidden ? 'Keep sidebar open' : 'Hide sidebar'}
                      onClick={() => { setNavHidden(!navHidden); setPeek(false); }} />
                  }
                />
              }
              footer={page === 'excel' && sheet && (
                <VStack className="active-card" gap={1}>
                  <Text type="supporting" weight="semibold">ACTIVE DRAWING</Text>
                  <Text type="code" maxLines={1}>{sheet.name}</Text>
                  <HStack hAlign="between" width="100%">
                    <Text type="supporting">{sheet.kind} · {sheet.dims} dimensions</Text>
                    <Text type="supporting">Unit: mm</Text>
                  </HStack>
                </VStack>
              )}
            >
              {PAGES.map((p) => (
                <SideNavItem key={p.key} label={p.label} href={p.href} icon={ICONS[p.key]} isSelected={page === p.key} />
              ))}
            </SideNav>
          </Stack>
        )}
        {/* Both stay mounted so an uploaded assembly and its drawing survive a visit to the other page. */}
        <Stack className={page === 'drawing' ? 'page-slot' : 'page-slot is-hidden'} gap={0}>
          <DrawingPage />
        </Stack>
        <Stack className={page === 'excel' ? 'page-slot' : 'page-slot is-hidden'} gap={0}>
          <ExcelPage onActive={setSheet} />
        </Stack>
      </HStack>
    </Theme>
  );
}
