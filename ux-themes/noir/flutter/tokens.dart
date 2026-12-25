// Noir — UX theme tokens for Flutter, built by scripts/build_ux_themes.py from theme.json.
// The same values as web/tokens.css. Widgets use these constants and the theme below, never a raw Color
// or a Material palette colour.
import 'package:material_ui/material_ui.dart';

class UxTokens {
  static const fontSans = 'Inter';
  static const fontSansFallback = <String>['Helvetica Neue', 'Helvetica', 'Arial'];
  static const fontDisplay = 'Inter Tight';
  static const fontDisplayFallback = <String>['Inter', 'Helvetica Neue', 'Helvetica'];
  static const fontMono = 'JetBrains Mono';
  static const fontMonoFallback = <String>['SFMono-Regular', 'Menlo'];
  static const fontSerif = 'Source Serif 4';
  static const fontSerifFallback = <String>['Iowan Old Style', 'Georgia'];
  static const wideWidth = 1320.0;
  static const proseWidth = 680.0;
  static const radiusMedia = 0.0;
  static const gaugeValue = 50.0;
  static const textXs = 12.0;
  static const textSm = 13.0;
  static const textMd = 15.0;
  static const textLg = 18.0;
  static const textXl = 24.0;
  static const text2xl = 32.0;
  static const text3xl = 56.0;
  static const weightRegular = 400.0;
  static const weightMedium = 500.0;
  static const weightHeading = 600.0;
  static const weightDisplay = 600.0;
  static const leadingTight = 1.08;
  static const leadingNormal = 1.6;
  static const space1 = 4.0;
  static const space2 = 8.0;
  static const space3 = 12.0;
  static const space4 = 16.0;
  static const space5 = 20.0;
  static const space6 = 24.0;
  static const space8 = 32.0;
  static const space10 = 40.0;
  static const space12 = 48.0;
  static const radiusXs = 0.0;
  static const radiusSm = 0.0;
  static const radiusMd = 0.0;
  static const radiusLg = 0.0;
  static const radiusFull = 999.0;
  static const radiusControl = 0.0;
  static const radiusCard = 0.0;
  static const radiusDialog = 0.0;
  static const radiusMenu = 0.0;
  static const radiusBadge = 0.0;
  static const radiusAvatar = 999.0;
  static const radiusToast = 0.0;
  static const controlHeightSm = 28.0;
  static const controlHeight = 38.0;
  static const controlHeightLg = 46.0;
  static const rowHeight = 52.0;
  static const topbarHeight = 64.0;
  static const sidebarWidth = 232.0;
  static const contentWidth = 1120.0;
  static const switchWidth = 34.0;
  static const switchHeight = 20.0;
  static const focusWidth = 2.0;
  static const focusOffset = 2.0;
  static const pressScale = 1.0;
  static const lift = 0.0;
  static const enterDistance = 12.0;
  static const enterScale = 1.0;
  static const zSticky = 50.0;
  static const zOverlay = 900.0;
  static const zModal = 1000.0;
  static const colorBg = Color(0xFFFFFFFF);
  static const colorSurface = Color(0xFFFFFFFF);
  static const colorSurface2 = Color(0xFFF4F4F4);
  static const colorSurface3 = Color(0xFFE8E8E8);
  static const colorField = Color(0xFFFFFFFF);
  static const colorTopbar = Color(0xD1FFFFFF);
  static const colorSidebar = Color(0xFFF4F4F4);
  static const colorOverlaySurface = Color(0xFFFFFFFF);
  static const colorBorder = Color(0xFFE2E2E2);
  static const colorBorderStrong = Color(0xFF0A0A0A);
  static const colorCardBorder = Color(0xFFE2E2E2);
  static const colorText = Color(0xFF0A0A0A);
  static const colorTextMuted = Color(0xFF4D4D4D);
  static const colorTextSubtle = Color(0xFF686868);
  static const colorLink = Color(0xFF0A0A0A);
  static const colorPrimary = Color(0xFF0A0A0A);
  static const colorPrimaryHover = Color(0xFF333333);
  static const colorOnPrimary = Color(0xFFFFFFFF);
  static const colorPrimarySoft = Color(0x1A0A0A0A);
  static const colorSecondaryContainer = Color(0xFFEDEDED);
  static const colorOnSecondaryContainer = Color(0xFF0A0A0A);
  static const colorSuccess = Color(0xFF197436);
  static const colorSuccessSoft = Color(0x1F1B7F3B);
  static const colorWarning = Color(0xFF8A5A00);
  static const colorWarningSoft = Color(0x1F8A5A00);
  static const colorDanger = Color(0xFFC4161C);
  static const colorDangerSoft = Color(0x1AC4161C);
  static const colorOnDanger = Color(0xFFFFFFFF);
  static const colorFocus = Color(0xFF0A0A0A);
  static const colorFocusSoft = Color(0x4C0A0A0A);
  static const colorHover = Color(0x0A0A0A0A);
  static const colorHoverSolid = Color(0xFFF4F4F4);
  static const colorSelected = Color(0x140A0A0A);
  static const colorSelection = Color(0x2E0A0A0A);
  static const colorScrim = Color(0x660A0A0A);
  static const colorTooltip = Color(0xFF0A0A0A);
  static const colorOnTooltip = Color(0xFFFFFFFF);
  static const colorToast = Color(0xFF0A0A0A);
  static const colorOnToast = Color(0xFFFFFFFF);
  static const colorToastAction = Color(0xFFFFFFFF);
  static const colorPrimaryText = Color(0xFF0A0A0A);
  static const darkColorBg = Color(0xFF0A0A0A);
  static const darkColorSurface = Color(0xFF111111);
  static const darkColorSurface2 = Color(0xFF1A1A1A);
  static const darkColorSurface3 = Color(0xFF262626);
  static const darkColorField = Color(0xFF111111);
  static const darkColorTopbar = Color(0xD10A0A0A);
  static const darkColorSidebar = Color(0xFF0A0A0A);
  static const darkColorOverlaySurface = Color(0xFF111111);
  static const darkColorBorder = Color(0xFF262626);
  static const darkColorBorderStrong = Color(0xFFF5F5F5);
  static const darkColorCardBorder = Color(0xFF262626);
  static const darkColorText = Color(0xFFF5F5F5);
  static const darkColorTextMuted = Color(0xFFB3B3B3);
  static const darkColorTextSubtle = Color(0xFF8C8C8C);
  static const darkColorLink = Color(0xFFF5F5F5);
  static const darkColorPrimary = Color(0xFFF5F5F5);
  static const darkColorPrimaryHover = Color(0xFFD9D9D9);
  static const darkColorOnPrimary = Color(0xFF0A0A0A);
  static const darkColorPrimarySoft = Color(0x29F5F5F5);
  static const darkColorSecondaryContainer = Color(0xFF262626);
  static const darkColorOnSecondaryContainer = Color(0xFFF5F5F5);
  static const darkColorSuccess = Color(0xFF4ADE80);
  static const darkColorSuccessSoft = Color(0x244ADE80);
  static const darkColorWarning = Color(0xFFFACC15);
  static const darkColorWarningSoft = Color(0x24FACC15);
  static const darkColorDanger = Color(0xFFFF6B6B);
  static const darkColorDangerSoft = Color(0x24FF6B6B);
  static const darkColorOnDanger = Color(0xFF0A0A0A);
  static const darkColorFocus = Color(0xFFF5F5F5);
  static const darkColorFocusSoft = Color(0x4CF5F5F5);
  static const darkColorHover = Color(0x0DF5F5F5);
  static const darkColorHoverSolid = Color(0xFF1A1A1A);
  static const darkColorSelected = Color(0x24F5F5F5);
  static const darkColorSelection = Color(0x4CF5F5F5);
  static const darkColorScrim = Color(0x99000000);
  static const darkColorTooltip = Color(0xFFF5F5F5);
  static const darkColorOnTooltip = Color(0xFF0A0A0A);
  static const darkColorToast = Color(0xFF262626);
  static const darkColorOnToast = Color(0xFFF5F5F5);
  static const darkColorToastAction = Color(0xFFFFFFFF);
  static const darkColorPrimaryText = Color(0xFFF5F5F5);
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
