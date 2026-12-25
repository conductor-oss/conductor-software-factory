// Ops — UX theme tokens for Flutter, built by scripts/build_ux_themes.py from theme.json.
// The same values as web/tokens.css. Widgets use these constants and the theme below, never a raw Color
// or a Material palette colour.
import 'package:material_ui/material_ui.dart';

class UxTokens {
  static const fontSans = 'IBM Plex Sans';
  static const fontSansFallback = <String>['Segoe UI'];
  static const fontDisplay = 'IBM Plex Sans';
  static const fontDisplayFallback = <String>[];
  static const fontMono = 'IBM Plex Mono';
  static const fontMonoFallback = <String>['SFMono-Regular', 'Menlo'];
  static const wideWidth = 1440.0;
  static const proseWidth = 680.0;
  static const radiusMedia = 2.0;
  static const gaugeValue = 50.0;
  static const textXs = 11.0;
  static const textSm = 12.0;
  static const textMd = 13.0;
  static const textLg = 15.0;
  static const textXl = 18.0;
  static const text2xl = 22.0;
  static const text3xl = 28.0;
  static const weightRegular = 400.0;
  static const weightMedium = 500.0;
  static const weightHeading = 600.0;
  static const weightDisplay = 600.0;
  static const leadingTight = 1.2;
  static const leadingNormal = 1.45;
  static const space1 = 2.0;
  static const space2 = 4.0;
  static const space3 = 8.0;
  static const space4 = 12.0;
  static const space5 = 16.0;
  static const space6 = 20.0;
  static const space8 = 24.0;
  static const space10 = 32.0;
  static const space12 = 40.0;
  static const radiusXs = 2.0;
  static const radiusSm = 2.0;
  static const radiusMd = 2.0;
  static const radiusLg = 4.0;
  static const radiusFull = 999.0;
  static const radiusControl = 2.0;
  static const radiusCard = 2.0;
  static const radiusDialog = 4.0;
  static const radiusMenu = 2.0;
  static const radiusBadge = 2.0;
  static const radiusAvatar = 2.0;
  static const radiusToast = 2.0;
  static const controlHeightSm = 24.0;
  static const controlHeight = 28.0;
  static const controlHeightLg = 36.0;
  static const rowHeight = 28.0;
  static const topbarHeight = 40.0;
  static const sidebarWidth = 208.0;
  static const contentWidth = 1600.0;
  static const switchWidth = 28.0;
  static const switchHeight = 16.0;
  static const focusWidth = 2.0;
  static const focusOffset = 1.0;
  static const pressScale = 1.0;
  static const lift = 0.0;
  static const enterDistance = 4.0;
  static const enterScale = 1.0;
  static const zSticky = 50.0;
  static const zOverlay = 900.0;
  static const zModal = 1000.0;
  static const colorBg = Color(0xFFF2F4F7);
  static const colorSurface = Color(0xFFFFFFFF);
  static const colorSurface2 = Color(0xFFEAEDF1);
  static const colorSurface3 = Color(0xFFDDE2E8);
  static const colorField = Color(0xFFFFFFFF);
  static const colorTopbar = Color(0xFFFFFFFF);
  static const colorSidebar = Color(0xFFF7F8FA);
  static const colorOverlaySurface = Color(0xFFFFFFFF);
  static const colorBorder = Color(0xFFD9DEE5);
  static const colorBorderStrong = Color(0xFFB4BCC7);
  static const colorCardBorder = Color(0xFFD9DEE5);
  static const colorText = Color(0xFF0E1217);
  static const colorTextMuted = Color(0xFF36404C);
  static const colorTextSubtle = Color(0xFF525D6A);
  static const colorLink = Color(0xFF0A5F6E);
  static const colorPrimary = Color(0xFF0B6F80);
  static const colorPrimaryHover = Color(0xFF095C6A);
  static const colorOnPrimary = Color(0xFFFFFFFF);
  static const colorPrimarySoft = Color(0x1A0B6F80);
  static const colorSecondaryContainer = Color(0xFFE0EFF1);
  static const colorOnSecondaryContainer = Color(0xFF084C57);
  static const colorSuccess = Color(0xFF16692E);
  static const colorSuccessSoft = Color(0x1A16692E);
  static const colorWarning = Color(0xFF7D5200);
  static const colorWarningSoft = Color(0x1F7D5200);
  static const colorDanger = Color(0xFFB3261E);
  static const colorDangerSoft = Color(0x1AB3261E);
  static const colorOnDanger = Color(0xFFFFFFFF);
  static const colorFocus = Color(0xFF0B6F80);
  static const colorFocusSoft = Color(0x400B6F80);
  static const colorHover = Color(0x0A0E1217);
  static const colorHoverSolid = Color(0xFFF4F6F8);
  static const colorSelected = Color(0x140B6F80);
  static const colorSelection = Color(0x330B6F80);
  static const colorScrim = Color(0x800E1217);
  static const colorTooltip = Color(0xFF1B2129);
  static const colorOnTooltip = Color(0xFFF2F4F7);
  static const colorToast = Color(0xFF1B2129);
  static const colorOnToast = Color(0xFFF2F4F7);
  static const colorToastAction = Color(0xFF5CD3E6);
  static const colorPrimaryText = Color(0xFF0B6C7C);
  static const darkColorBg = Color(0xFF0A0D11);
  static const darkColorSurface = Color(0xFF11151A);
  static const darkColorSurface2 = Color(0xFF171C22);
  static const darkColorSurface3 = Color(0xFF212830);
  static const darkColorField = Color(0xFF0D1014);
  static const darkColorTopbar = Color(0xFF0D1014);
  static const darkColorSidebar = Color(0xFF0D1014);
  static const darkColorOverlaySurface = Color(0xFF171C22);
  static const darkColorBorder = Color(0xFF232A33);
  static const darkColorBorderStrong = Color(0xFF3A4450);
  static const darkColorCardBorder = Color(0xFF232A33);
  static const darkColorText = Color(0xFFE4E8EE);
  static const darkColorTextMuted = Color(0xFFAEB7C2);
  static const darkColorTextSubtle = Color(0xFF8D98A5);
  static const darkColorLink = Color(0xFF5CD3E6);
  static const darkColorPrimary = Color(0xFF3CC4DA);
  static const darkColorPrimaryHover = Color(0xFF6AD3E4);
  static const darkColorOnPrimary = Color(0xFF04181C);
  static const darkColorPrimarySoft = Color(0x243CC4DA);
  static const darkColorSecondaryContainer = Color(0xFF12333A);
  static const darkColorOnSecondaryContainer = Color(0xFFA6E9F3);
  static const darkColorSuccess = Color(0xFF4CC870);
  static const darkColorSuccessSoft = Color(0x244CC870);
  static const darkColorWarning = Color(0xFFE8B341);
  static const darkColorWarningSoft = Color(0x24E8B341);
  static const darkColorDanger = Color(0xFFFF7A70);
  static const darkColorDangerSoft = Color(0x24FF7A70);
  static const darkColorOnDanger = Color(0xFF1A0402);
  static const darkColorFocus = Color(0xFF5CD3E6);
  static const darkColorFocusSoft = Color(0x4C5CD3E6);
  static const darkColorHover = Color(0x0DE4E8EE);
  static const darkColorHoverSolid = Color(0xFF171C22);
  static const darkColorSelected = Color(0x1F3CC4DA);
  static const darkColorSelection = Color(0x4C3CC4DA);
  static const darkColorScrim = Color(0x99000000);
  static const darkColorTooltip = Color(0xFFE4E8EE);
  static const darkColorOnTooltip = Color(0xFF0A0D11);
  static const darkColorToast = Color(0xFF212830);
  static const darkColorOnToast = Color(0xFFE4E8EE);
  static const darkColorToastAction = Color(0xFF5CD3E6);
  static const darkColorPrimaryText = Color(0xFF3CC4DA);
}

ThemeData uxTheme(Brightness brightness) {
  final dark = brightness == Brightness.dark;
  final scheme = ColorScheme(
    brightness: brightness,
    primary: dark ? UxTokens.darkColorPrimary : UxTokens.colorPrimary,
    onPrimary: dark ? UxTokens.darkColorOnPrimary : UxTokens.colorOnPrimary,
    secondary: dark ? UxTokens.darkColorPrimary : UxTokens.colorPrimary,
    onSecondary: dark ? UxTokens.darkColorOnPrimary : UxTokens.colorOnPrimary,
    error: dark ? UxTokens.darkColorDanger : UxTokens.colorDanger,
    onError: dark ? UxTokens.darkColorOnDanger : UxTokens.colorOnDanger,
    surface: dark ? UxTokens.darkColorSurface : UxTokens.colorSurface,
    onSurface: dark ? UxTokens.darkColorText : UxTokens.colorText,
  );
  return ThemeData(
    colorScheme: scheme,
    fontFamily: UxTokens.fontSans.isEmpty ? null : UxTokens.fontSans,
    fontFamilyFallback: UxTokens.fontSansFallback,
    scaffoldBackgroundColor: dark ? UxTokens.darkColorBg : UxTokens.colorBg,
    useMaterial3: true,
    cardTheme: CardThemeData(
      color: scheme.surface,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(UxTokens.radiusCard)),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(UxTokens.radiusControl)),
        minimumSize: Size(64, UxTokens.controlHeight),
      ),
    ),
  );
}
