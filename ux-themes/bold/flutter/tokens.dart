// Bold — UX theme tokens for Flutter, built by scripts/build_ux_themes.py from theme.json.
// The same values as web/tokens.css. Widgets use these constants and the theme below, never a raw Color
// or a Material palette colour.
import 'package:material_ui/material_ui.dart';

class UxTokens {
  static const fontSans = 'Space Grotesk';
  static const fontSansFallback = <String>['Archivo'];
  static const fontDisplay = 'Archivo Black';
  static const fontDisplayFallback = <String>['Space Grotesk'];
  static const fontMono = 'JetBrains Mono';
  static const fontMonoFallback = <String>['SFMono-Regular', 'Menlo'];
  static const fontSerif = 'Source Serif 4';
  static const fontSerifFallback = <String>['Iowan Old Style', 'Georgia'];
  static const wideWidth = 1240.0;
  static const proseWidth = 680.0;
  static const radiusMedia = 12.0;
  static const gaugeValue = 50.0;
  static const textXs = 12.0;
  static const textSm = 13.0;
  static const textMd = 16.0;
  static const textLg = 18.0;
  static const textXl = 24.0;
  static const text2xl = 32.0;
  static const text3xl = 56.0;
  static const weightRegular = 400.0;
  static const weightMedium = 600.0;
  static const weightHeading = 700.0;
  static const weightDisplay = 800.0;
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
  static const radiusXs = 4.0;
  static const radiusSm = 6.0;
  static const radiusMd = 8.0;
  static const radiusLg = 12.0;
  static const radiusFull = 999.0;
  static const radiusControl = 8.0;
  static const radiusCard = 12.0;
  static const radiusDialog = 14.0;
  static const radiusMenu = 10.0;
  static const radiusBadge = 999.0;
  static const radiusAvatar = 999.0;
  static const radiusToast = 10.0;
  static const controlHeightSm = 28.0;
  static const controlHeight = 44.0;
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
  static const enterDistance = 12.0;
  static const enterScale = 1.0;
  static const zSticky = 50.0;
  static const zOverlay = 900.0;
  static const zModal = 1000.0;
  static const colorBg = Color(0xFFFFFBEF);
  static const colorSurface = Color(0xFFFFFFFF);
  static const colorSurface2 = Color(0xFFFFF3CC);
  static const colorSurface3 = Color(0xFFFFE58A);
  static const colorField = Color(0xFFFFFFFF);
  static const colorTopbar = Color(0xD1FFFBEF);
  static const colorSidebar = Color(0xFFFFF3CC);
  static const colorOverlaySurface = Color(0xFFFFFFFF);
  static const colorBorder = Color(0xFF111111);
  static const colorBorderStrong = Color(0xFF111111);
  static const colorCardBorder = Color(0xFF111111);
  static const colorText = Color(0xFF111111);
  static const colorTextMuted = Color(0xFF3D3D3D);
  static const colorTextSubtle = Color(0xFF595959);
  static const colorLink = Color(0xFF111111);
  static const colorPrimary = Color(0xFFFF5CA8);
  static const colorPrimaryHover = Color(0xFFFF85BE);
  static const colorOnPrimary = Color(0xFF111111);
  static const colorPrimarySoft = Color(0x1AFF5CA8);
  static const colorSecondaryContainer = Color(0xFFC7F0FF);
  static const colorOnSecondaryContainer = Color(0xFF111111);
  static const colorSuccess = Color(0xFF0A733A);
  static const colorSuccessSoft = Color(0x1F0B7A3E);
  static const colorWarning = Color(0xFF8A5A00);
  static const colorWarningSoft = Color(0x1F8A5A00);
  static const colorDanger = Color(0xFFC6102E);
  static const colorDangerSoft = Color(0x1AC8102E);
  static const colorOnDanger = Color(0xFFFFFFFF);
  static const colorFocus = Color(0xFF111111);
  static const colorFocusSoft = Color(0x4C111111);
  static const colorHover = Color(0x0A111111);
  static const colorHoverSolid = Color(0xFFFFF3CC);
  static const colorSelected = Color(0x14FF5CA8);
  static const colorSelection = Color(0x2EFF5CA8);
  static const colorScrim = Color(0x66111111);
  static const colorTooltip = Color(0xFF111111);
  static const colorOnTooltip = Color(0xFFFFFBEF);
  static const colorToast = Color(0xFF111111);
  static const colorOnToast = Color(0xFFFFFBEF);
  static const colorToastAction = Color(0xFFFFD43B);
  static const colorPrimaryText = Color(0xFFAD3F72);
  static const darkColorBg = Color(0xFF121212);
  static const darkColorSurface = Color(0xFF1C1C1C);
  static const darkColorSurface2 = Color(0xFF262626);
  static const darkColorSurface3 = Color(0xFF333333);
  static const darkColorField = Color(0xFF1C1C1C);
  static const darkColorTopbar = Color(0xD1121212);
  static const darkColorSidebar = Color(0xFF121212);
  static const darkColorOverlaySurface = Color(0xFF1C1C1C);
  static const darkColorBorder = Color(0xFFFAFAFA);
  static const darkColorBorderStrong = Color(0xFFFAFAFA);
  static const darkColorCardBorder = Color(0xFFFAFAFA);
  static const darkColorText = Color(0xFFFAFAFA);
  static const darkColorTextMuted = Color(0xFFC7C7C7);
  static const darkColorTextSubtle = Color(0xFFA3A3A3);
  static const darkColorLink = Color(0xFFFFD43B);
  static const darkColorPrimary = Color(0xFFFF7AB8);
  static const darkColorPrimaryHover = Color(0xFFFF9CCB);
  static const darkColorOnPrimary = Color(0xFF111111);
  static const darkColorPrimarySoft = Color(0x29FF7AB8);
  static const darkColorSecondaryContainer = Color(0xFF0F3B4D);
  static const darkColorOnSecondaryContainer = Color(0xFFC7F0FF);
  static const darkColorSuccess = Color(0xFF4ADE80);
  static const darkColorSuccessSoft = Color(0x244ADE80);
  static const darkColorWarning = Color(0xFFFFD43B);
  static const darkColorWarningSoft = Color(0x24FFD43B);
  static const darkColorDanger = Color(0xFFFF6E6E);
  static const darkColorDangerSoft = Color(0x24FF6B6B);
  static const darkColorOnDanger = Color(0xFF111111);
  static const darkColorFocus = Color(0xFFFFD43B);
  static const darkColorFocusSoft = Color(0x4CFFD43B);
  static const darkColorHover = Color(0x0DFAFAFA);
  static const darkColorHoverSolid = Color(0xFF262626);
  static const darkColorSelected = Color(0x24FF7AB8);
  static const darkColorSelection = Color(0x4CFF7AB8);
  static const darkColorScrim = Color(0x99000000);
  static const darkColorTooltip = Color(0xFFFAFAFA);
  static const darkColorOnTooltip = Color(0xFF121212);
  static const darkColorToast = Color(0xFF333333);
  static const darkColorOnToast = Color(0xFFFAFAFA);
  static const darkColorToastAction = Color(0xFFFFD43B);
  static const darkColorPrimaryText = Color(0xFFFF7AB8);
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
