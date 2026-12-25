// Legible — UX theme tokens for Flutter, built by scripts/build_ux_themes.py from theme.json.
// The same values as web/tokens.css. Widgets use these constants and the theme below, never a raw Color
// or a Material palette colour.
import 'package:material_ui/material_ui.dart';

class UxTokens {
  static const fontSans = 'Atkinson Hyperlegible Next';
  static const fontSansFallback = <String>['Verdana', 'Tahoma'];
  static const fontDisplay = 'Atkinson Hyperlegible Next';
  static const fontDisplayFallback = <String>['Verdana'];
  static const fontMono = 'Atkinson Hyperlegible Mono';
  static const fontMonoFallback = <String>['Consolas', 'Menlo'];
  static const wideWidth = 1240.0;
  static const proseWidth = 680.0;
  static const radiusMedia = 8.0;
  static const gaugeValue = 50.0;
  static const textXs = 15.0;
  static const textSm = 16.0;
  static const textMd = 18.0;
  static const textLg = 21.0;
  static const textXl = 25.0;
  static const text2xl = 32.0;
  static const text3xl = 42.0;
  static const weightRegular = 400.0;
  static const weightMedium = 600.0;
  static const weightHeading = 700.0;
  static const weightDisplay = 800.0;
  static const leadingTight = 1.2;
  static const leadingNormal = 1.6;
  static const space1 = 4.0;
  static const space2 = 8.0;
  static const space3 = 12.0;
  static const space4 = 16.0;
  static const space5 = 24.0;
  static const space6 = 28.0;
  static const space8 = 40.0;
  static const space10 = 48.0;
  static const space12 = 64.0;
  static const radiusXs = 2.0;
  static const radiusSm = 4.0;
  static const radiusMd = 6.0;
  static const radiusLg = 8.0;
  static const radiusFull = 999.0;
  static const radiusControl = 6.0;
  static const radiusCard = 8.0;
  static const radiusDialog = 8.0;
  static const radiusMenu = 6.0;
  static const radiusBadge = 4.0;
  static const radiusAvatar = 999.0;
  static const radiusToast = 6.0;
  static const controlHeightSm = 44.0;
  static const controlHeight = 48.0;
  static const controlHeightLg = 56.0;
  static const rowHeight = 56.0;
  static const topbarHeight = 72.0;
  static const sidebarWidth = 264.0;
  static const contentWidth = 1100.0;
  static const switchWidth = 52.0;
  static const switchHeight = 30.0;
  static const focusWidth = 3.0;
  static const focusOffset = 3.0;
  static const pressScale = 1.0;
  static const lift = 0.0;
  static const enterDistance = 0.0;
  static const enterScale = 1.0;
  static const zSticky = 50.0;
  static const zOverlay = 900.0;
  static const zModal = 1000.0;
  static const colorBg = Color(0xFFFFFFFF);
  static const colorSurface = Color(0xFFFFFFFF);
  static const colorSurface2 = Color(0xFFF2F2F2);
  static const colorSurface3 = Color(0xFFE6E6E6);
  static const colorField = Color(0xFFFFFFFF);
  static const colorTopbar = Color(0xFFFFFFFF);
  static const colorSidebar = Color(0xFFF7F7F7);
  static const colorOverlaySurface = Color(0xFFFFFFFF);
  static const colorBorder = Color(0xFF767676);
  static const colorBorderStrong = Color(0xFF1A1A1A);
  static const colorCardBorder = Color(0xFF767676);
  static const colorText = Color(0xFF0A0A0A);
  static const colorTextMuted = Color(0xFF262626);
  static const colorTextSubtle = Color(0xFF383838);
  static const colorLink = Color(0xFF0B3B8C);
  static const colorPrimary = Color(0xFF0B3B8C);
  static const colorPrimaryHover = Color(0xFF072A66);
  static const colorOnPrimary = Color(0xFFFFFFFF);
  static const colorPrimarySoft = Color(0x140B3B8C);
  static const colorSecondaryContainer = Color(0xFFE3EAF6);
  static const colorOnSecondaryContainer = Color(0xFF0A2F70);
  static const colorSuccess = Color(0xFF0B561D);
  static const colorSuccessSoft = Color(0x140B5A1E);
  static const colorWarning = Color(0xFF663F00);
  static const colorWarningSoft = Color(0x14663F00);
  static const colorDanger = Color(0xFF970010);
  static const colorDangerSoft = Color(0x12990010);
  static const colorOnDanger = Color(0xFFFFFFFF);
  static const colorFocus = Color(0xFF0A0A0A);
  static const colorFocusSoft = Color(0xE6FFD500);
  static const colorHover = Color(0x0F0B3B8C);
  static const colorHoverSolid = Color(0xFFF2F2F2);
  static const colorSelected = Color(0x140B3B8C);
  static const colorSelection = Color(0x99FFD500);
  static const colorScrim = Color(0xB2000000);
  static const colorTooltip = Color(0xFF0A0A0A);
  static const colorOnTooltip = Color(0xFFFFFFFF);
  static const colorToast = Color(0xFF0A0A0A);
  static const colorOnToast = Color(0xFFFFFFFF);
  static const colorToastAction = Color(0xFFFFD500);
  static const colorPrimaryText = Color(0xFF0B3B8C);
  static const darkColorBg = Color(0xFF000000);
  static const darkColorSurface = Color(0xFF0D0D0D);
  static const darkColorSurface2 = Color(0xFF1A1A1A);
  static const darkColorSurface3 = Color(0xFF262626);
  static const darkColorField = Color(0xFF000000);
  static const darkColorTopbar = Color(0xFF000000);
  static const darkColorSidebar = Color(0xFF0D0D0D);
  static const darkColorOverlaySurface = Color(0xFF0D0D0D);
  static const darkColorBorder = Color(0xFF8C8C8C);
  static const darkColorBorderStrong = Color(0xFFF2F2F2);
  static const darkColorCardBorder = Color(0xFF8C8C8C);
  static const darkColorText = Color(0xFFFFFFFF);
  static const darkColorTextMuted = Color(0xFFE6E6E6);
  static const darkColorTextSubtle = Color(0xFFCCCCCC);
  static const darkColorLink = Color(0xFF9EC3FF);
  static const darkColorPrimary = Color(0xFF9EC3FF);
  static const darkColorPrimaryHover = Color(0xFFC2D9FF);
  static const darkColorOnPrimary = Color(0xFF000000);
  static const darkColorPrimarySoft = Color(0x249EC3FF);
  static const darkColorSecondaryContainer = Color(0xFF14243F);
  static const darkColorOnSecondaryContainer = Color(0xFFCFE0FF);
  static const darkColorSuccess = Color(0xFF7EE89A);
  static const darkColorSuccessSoft = Color(0x1F7EE89A);
  static const darkColorWarning = Color(0xFFFFD166);
  static const darkColorWarningSoft = Color(0x1FFFD166);
  static const darkColorDanger = Color(0xFFFF9F97);
  static const darkColorDangerSoft = Color(0x1FFF9C94);
  static const darkColorOnDanger = Color(0xFF000000);
  static const darkColorFocus = Color(0xFFFFD500);
  static const darkColorFocusSoft = Color(0xF2000000);
  static const darkColorHover = Color(0x14FFFFFF);
  static const darkColorHoverSolid = Color(0xFF1A1A1A);
  static const darkColorSelected = Color(0x249EC3FF);
  static const darkColorSelection = Color(0x73FFD500);
  static const darkColorScrim = Color(0xCC000000);
  static const darkColorTooltip = Color(0xFFFFFFFF);
  static const darkColorOnTooltip = Color(0xFF000000);
  static const darkColorToast = Color(0xFFFFFFFF);
  static const darkColorOnToast = Color(0xFF000000);
  static const darkColorToastAction = Color(0xFF0B3B8C);
  static const darkColorPrimaryText = Color(0xFF9EC3FF);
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
