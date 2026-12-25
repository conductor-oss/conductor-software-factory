// Fluid — UX theme tokens for Flutter, built by scripts/build_ux_themes.py from theme.json.
// The same values as web/tokens.css. Widgets use these constants and the theme below, never a raw Color
// or a Material palette colour.
import 'package:material_ui/material_ui.dart';

class UxTokens {
  static const fontSans = '';
  static const fontSansFallback = <String>['SF Pro Text', 'Inter'];
  static const fontDisplay = '';
  static const fontDisplayFallback = <String>['SF Pro Display', 'Inter'];
  static const fontMono = 'JetBrains Mono';
  static const fontMonoFallback = <String>['SFMono-Regular', 'Menlo'];
  static const wideWidth = 1240.0;
  static const proseWidth = 680.0;
  static const radiusMedia = 16.0;
  static const gaugeValue = 50.0;
  static const textXs = 12.0;
  static const textSm = 15.0;
  static const textMd = 17.0;
  static const textLg = 20.0;
  static const textXl = 22.0;
  static const text2xl = 28.0;
  static const text3xl = 34.0;
  static const weightRegular = 400.0;
  static const weightMedium = 500.0;
  static const weightHeading = 600.0;
  static const weightDisplay = 700.0;
  static const leadingTight = 1.2;
  static const leadingNormal = 1.3;
  static const space1 = 4.0;
  static const space2 = 8.0;
  static const space3 = 12.0;
  static const space4 = 16.0;
  static const space5 = 20.0;
  static const space6 = 24.0;
  static const space8 = 32.0;
  static const space10 = 40.0;
  static const space12 = 48.0;
  static const radiusXs = 4.0;
  static const radiusSm = 10.0;
  static const radiusMd = 12.0;
  static const radiusLg = 16.0;
  static const radiusFull = 999.0;
  static const radiusControl = 12.0;
  static const radiusCard = 16.0;
  static const radiusDialog = 26.0;
  static const radiusMenu = 14.0;
  static const radiusBadge = 999.0;
  static const radiusAvatar = 999.0;
  static const radiusToast = 16.0;
  static const controlHeightSm = 34.0;
  static const controlHeight = 44.0;
  static const controlHeightLg = 50.0;
  static const rowHeight = 48.0;
  static const topbarHeight = 52.0;
  static const sidebarWidth = 232.0;
  static const contentWidth = 1200.0;
  static const switchWidth = 51.0;
  static const switchHeight = 31.0;
  static const focusWidth = 2.0;
  static const focusOffset = 2.0;
  static const pressScale = 0.97;
  static const lift = 0.0;
  static const enterDistance = 12.0;
  static const enterScale = 0.96;
  static const zSticky = 50.0;
  static const zOverlay = 900.0;
  static const zModal = 1000.0;
  static const colorBg = Color(0xFFF2F2F7);
  static const colorSurface = Color(0xFFFFFFFF);
  static const colorSurface2 = Color(0xFFE9E9EE);
  static const colorSurface3 = Color(0xFFE0E0E6);
  static const colorField = Color(0x1F767680);
  static const colorTopbar = Color(0xC7F9F9F9);
  static const colorSidebar = Color(0xFFF2F2F7);
  static const colorOverlaySurface = Color(0xDBFFFFFF);
  static const colorBorder = Color(0x2E3C3C43);
  static const colorBorderStrong = Color(0x4A3C3C43);
  static const colorCardBorder = Color(0x003C3C43);
  static const colorText = Color(0xFF000000);
  static const colorTextMuted = Color(0xFF515155);
  static const colorTextSubtle = Color(0xFF606063);
  static const colorLink = Color(0xFF0858D4);
  static const colorPrimary = Color(0xFF156DF6);
  static const colorPrimaryHover = Color(0xFF1F6BE6);
  static const colorOnPrimary = Color(0xFFFFFFFF);
  static const colorPrimarySoft = Color(0x1F2E7CF6);
  static const colorSecondaryContainer = Color(0x1F2E7CF6);
  static const colorOnSecondaryContainer = Color(0xFF1F5FCC);
  static const colorSuccess = Color(0xFF1A6E2E);
  static const colorSuccessSoft = Color(0x2428A745);
  static const colorWarning = Color(0xFF8D5400);
  static const colorWarningSoft = Color(0x24E08600);
  static const colorDanger = Color(0xFFC10900);
  static const colorDangerSoft = Color(0x1FFF3B30);
  static const colorOnDanger = Color(0xFFFFFFFF);
  static const colorFocus = Color(0xFF2E7CF6);
  static const colorFocusSoft = Color(0x4C2E7CF6);
  static const colorHover = Color(0x0A000000);
  static const colorHoverSolid = Color(0xFFF7F7FA);
  static const colorSelected = Color(0x1F2E7CF6);
  static const colorSelection = Color(0x402E7CF6);
  static const colorScrim = Color(0x40000000);
  static const colorTooltip = Color(0xEB1E1E1E);
  static const colorOnTooltip = Color(0xFFFFFFFF);
  static const colorToast = Color(0xEB1E1E20);
  static const colorOnToast = Color(0xFFFFFFFF);
  static const colorToastAction = Color(0xFF64A8FF);
  static const colorPrimaryText = Color(0xFF115ACC);
  static const darkColorBg = Color(0xFF000000);
  static const darkColorSurface = Color(0xFF1C1C1E);
  static const darkColorSurface2 = Color(0xFF2C2C2E);
  static const darkColorSurface3 = Color(0xFF3A3A3C);
  static const darkColorField = Color(0x3D767680);
  static const darkColorTopbar = Color(0xC7161618);
  static const darkColorSidebar = Color(0xFF000000);
  static const darkColorOverlaySurface = Color(0xDB2C2C2E);
  static const darkColorBorder = Color(0x73545458);
  static const darkColorBorderStrong = Color(0xA6545458);
  static const darkColorCardBorder = Color(0x00000000);
  static const darkColorText = Color(0xFFFFFFFF);
  static const darkColorTextMuted = Color(0xFFBABABE);
  static const darkColorTextSubtle = Color(0xFFA9A9AA);
  static const darkColorLink = Color(0xFF6AABFF);
  static const darkColorPrimary = Color(0xFF3B8BFF);
  static const darkColorPrimaryHover = Color(0xFF5A9DFF);
  static const darkColorOnPrimary = Color(0xFF000000);
  static const darkColorPrimarySoft = Color(0x2E3B8BFF);
  static const darkColorSecondaryContainer = Color(0x2E3B8BFF);
  static const darkColorOnSecondaryContainer = Color(0xFF9CC5FF);
  static const darkColorSuccess = Color(0xFF30D158);
  static const darkColorSuccessSoft = Color(0x2930D158);
  static const darkColorWarning = Color(0xFFFF9F0A);
  static const darkColorWarningSoft = Color(0x29FF9F0A);
  static const darkColorDanger = Color(0xFFFF776F);
  static const darkColorDangerSoft = Color(0x29FF453A);
  static const darkColorOnDanger = Color(0xFF000000);
  static const darkColorFocus = Color(0xFF5A9DFF);
  static const darkColorFocusSoft = Color(0x663B8BFF);
  static const darkColorHover = Color(0x0FFFFFFF);
  static const darkColorHoverSolid = Color(0xFF2C2C2E);
  static const darkColorSelected = Color(0x333B8BFF);
  static const darkColorSelection = Color(0x593B8BFF);
  static const darkColorScrim = Color(0x80000000);
  static const darkColorTooltip = Color(0xF03A3A3C);
  static const darkColorOnTooltip = Color(0xFFFFFFFF);
  static const darkColorToast = Color(0xF03A3A3C);
  static const darkColorOnToast = Color(0xFFFFFFFF);
  static const darkColorToastAction = Color(0xFF7DB6FF);
  static const darkColorPrimaryText = Color(0xFF70AAFF);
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
