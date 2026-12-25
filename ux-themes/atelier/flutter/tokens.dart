// Atelier — UX theme tokens for Flutter, built by scripts/build_ux_themes.py from theme.json.
// The same values as web/tokens.css. Widgets use these constants and the theme below, never a raw Color
// or a Material palette colour.
import 'package:material_ui/material_ui.dart';

class UxTokens {
  static const fontSans = 'Jost';
  static const fontSansFallback = <String>['Avenir Next', 'Helvetica Neue'];
  static const fontDisplay = 'Cormorant Garamond';
  static const fontDisplayFallback = <String>['Cormorant', 'Playfair Display', 'Georgia'];
  static const fontMono = 'JetBrains Mono';
  static const fontMonoFallback = <String>['SFMono-Regular', 'Menlo'];
  static const fontSerif = 'Cormorant Garamond';
  static const fontSerifFallback = <String>['Georgia'];
  static const wideWidth = 1200.0;
  static const proseWidth = 680.0;
  static const radiusMedia = 2.0;
  static const gaugeValue = 50.0;
  static const textXs = 12.0;
  static const textSm = 13.0;
  static const textMd = 16.0;
  static const textLg = 19.0;
  static const textXl = 26.0;
  static const text2xl = 36.0;
  static const text3xl = 56.0;
  static const weightRegular = 400.0;
  static const weightMedium = 500.0;
  static const weightHeading = 500.0;
  static const weightDisplay = 400.0;
  static const leadingTight = 1.08;
  static const leadingNormal = 1.7;
  static const space1 = 4.0;
  static const space2 = 8.0;
  static const space3 = 12.0;
  static const space4 = 16.0;
  static const space5 = 20.0;
  static const space6 = 24.0;
  static const space8 = 32.0;
  static const space10 = 40.0;
  static const space12 = 48.0;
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
  static const radiusAvatar = 999.0;
  static const radiusToast = 2.0;
  static const controlHeightSm = 28.0;
  static const controlHeight = 46.0;
  static const controlHeightLg = 54.0;
  static const rowHeight = 52.0;
  static const topbarHeight = 64.0;
  static const sidebarWidth = 232.0;
  static const contentWidth = 1120.0;
  static const switchWidth = 34.0;
  static const switchHeight = 20.0;
  static const focusWidth = 2.0;
  static const focusOffset = 2.0;
  static const pressScale = 1.0;
  static const enterDistance = 12.0;
  static const enterScale = 1.0;
  static const zSticky = 50.0;
  static const zOverlay = 900.0;
  static const zModal = 1000.0;
  static const colorBg = Color(0xFFF7F3EC);
  static const colorSurface = Color(0xFFFBF8F3);
  static const colorSurface2 = Color(0xFFEFE8DC);
  static const colorSurface3 = Color(0xFFE4DACA);
  static const colorField = Color(0xFFFBF8F3);
  static const colorTopbar = Color(0xD1F7F3EC);
  static const colorSidebar = Color(0xFFEFE8DC);
  static const colorOverlaySurface = Color(0xFFFBF8F3);
  static const colorBorder = Color(0xFFE2D8C6);
  static const colorBorderStrong = Color(0xFFB9AA92);
  static const colorCardBorder = Color(0xFFE2D8C6);
  static const colorText = Color(0xFF1F1B16);
  static const colorTextMuted = Color(0xFF574E43);
  static const colorTextSubtle = Color(0xFF6A5F52);
  static const colorLink = Color(0xFF5B4426);
  static const colorPrimary = Color(0xFF5B4426);
  static const colorPrimaryHover = Color(0xFF46331B);
  static const colorOnPrimary = Color(0xFFFBF8F3);
  static const colorPrimarySoft = Color(0x1A5B4426);
  static const colorSecondaryContainer = Color(0xFFEADFCB);
  static const colorOnSecondaryContainer = Color(0xFF3D2D18);
  static const colorSuccess = Color(0xFF2F6A39);
  static const colorSuccessSoft = Color(0x1F2F6B3A);
  static const colorWarning = Color(0xFF825500);
  static const colorWarningSoft = Color(0x1F8A5A00);
  static const colorDanger = Color(0xFFA3242B);
  static const colorDangerSoft = Color(0x1AA3242B);
  static const colorOnDanger = Color(0xFFFBF8F3);
  static const colorFocus = Color(0xFF5B4426);
  static const colorFocusSoft = Color(0x4C5B4426);
  static const colorHover = Color(0x0A1F1B16);
  static const colorHoverSolid = Color(0xFFEFE8DC);
  static const colorSelected = Color(0x145B4426);
  static const colorSelection = Color(0x2E5B4426);
  static const colorScrim = Color(0x661F1B16);
  static const colorTooltip = Color(0xFF1F1B16);
  static const colorOnTooltip = Color(0xFFF7F3EC);
  static const colorToast = Color(0xFF1F1B16);
  static const colorOnToast = Color(0xFFF7F3EC);
  static const colorToastAction = Color(0xFFE9D7B5);
  static const colorPrimaryText = Color(0xFF5B4426);
  static const darkColorBg = Color(0xFF15120E);
  static const darkColorSurface = Color(0xFF1C1813);
  static const darkColorSurface2 = Color(0xFF241F18);
  static const darkColorSurface3 = Color(0xFF2F2820);
  static const darkColorField = Color(0xFF1C1813);
  static const darkColorTopbar = Color(0xD115120E);
  static const darkColorSidebar = Color(0xFF15120E);
  static const darkColorOverlaySurface = Color(0xFF1C1813);
  static const darkColorBorder = Color(0x1AF1EADF);
  static const darkColorBorderStrong = Color(0x33F1EADF);
  static const darkColorCardBorder = Color(0x14F1EADF);
  static const darkColorText = Color(0xFFF1EADF);
  static const darkColorTextMuted = Color(0xFFC2B6A4);
  static const darkColorTextSubtle = Color(0xFF9C8F7C);
  static const darkColorLink = Color(0xFFD7B98A);
  static const darkColorPrimary = Color(0xFFD7B98A);
  static const darkColorPrimaryHover = Color(0xFFE4CCA4);
  static const darkColorOnPrimary = Color(0xFF15120E);
  static const darkColorPrimarySoft = Color(0x29D7B98A);
  static const darkColorSecondaryContainer = Color(0xFF3A2F21);
  static const darkColorOnSecondaryContainer = Color(0xFFEBD9BB);
  static const darkColorSuccess = Color(0xFF7FC48C);
  static const darkColorSuccessSoft = Color(0x247FC48C);
  static const darkColorWarning = Color(0xFFE2B04A);
  static const darkColorWarningSoft = Color(0x24E2B04A);
  static const darkColorDanger = Color(0xFFF08A8F);
  static const darkColorDangerSoft = Color(0x24F08A8F);
  static const darkColorOnDanger = Color(0xFF15120E);
  static const darkColorFocus = Color(0xFFD7B98A);
  static const darkColorFocusSoft = Color(0x4CD7B98A);
  static const darkColorHover = Color(0x0DF1EADF);
  static const darkColorHoverSolid = Color(0xFF241F18);
  static const darkColorSelected = Color(0x24D7B98A);
  static const darkColorSelection = Color(0x4CD7B98A);
  static const darkColorScrim = Color(0x99000000);
  static const darkColorTooltip = Color(0xFFF1EADF);
  static const darkColorOnTooltip = Color(0xFF15120E);
  static const darkColorToast = Color(0xFF2F2820);
  static const darkColorOnToast = Color(0xFFF1EADF);
  static const darkColorToastAction = Color(0xFFD7B98A);
  static const darkColorPrimaryText = Color(0xFFD7B98A);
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
