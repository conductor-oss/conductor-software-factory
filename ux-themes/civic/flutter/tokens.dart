// Civic — UX theme tokens for Flutter, built by scripts/build_ux_themes.py from theme.json.
// The same values as web/tokens.css. Widgets use these constants and the theme below, never a raw Color
// or a Material palette colour.
import 'package:material_ui/material_ui.dart';

class UxTokens {
  static const fontSans = 'Public Sans';
  static const fontSansFallback = <String>['Source Sans 3', 'Arial'];
  static const fontDisplay = 'Public Sans';
  static const fontDisplayFallback = <String>['Arial'];
  static const fontMono = 'JetBrains Mono';
  static const fontMonoFallback = <String>['SFMono-Regular', 'Menlo'];
  static const fontSerif = 'Source Serif 4';
  static const fontSerifFallback = <String>['Iowan Old Style', 'Georgia'];
  static const wideWidth = 1020.0;
  static const proseWidth = 720.0;
  static const radiusMedia = 0.0;
  static const gaugeValue = 50.0;
  static const textXs = 12.0;
  static const textSm = 16.0;
  static const textMd = 19.0;
  static const textLg = 22.0;
  static const textXl = 27.0;
  static const text2xl = 36.0;
  static const text3xl = 48.0;
  static const weightRegular = 400.0;
  static const weightMedium = 600.0;
  static const weightHeading = 700.0;
  static const weightDisplay = 700.0;
  static const leadingTight = 1.08;
  static const leadingNormal = 1.5;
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
  static const controlHeightSm = 36.0;
  static const controlHeight = 46.0;
  static const controlHeightLg = 54.0;
  static const rowHeight = 52.0;
  static const topbarHeight = 64.0;
  static const sidebarWidth = 232.0;
  static const contentWidth = 1120.0;
  static const switchWidth = 34.0;
  static const switchHeight = 20.0;
  static const focusWidth = 3.0;
  static const focusOffset = 0.0;
  static const pressScale = 1.0;
  static const lift = 0.0;
  static const enterDistance = 12.0;
  static const enterScale = 1.0;
  static const zSticky = 50.0;
  static const zOverlay = 900.0;
  static const zModal = 1000.0;
  static const colorBg = Color(0xFFFFFFFF);
  static const colorSurface = Color(0xFFFFFFFF);
  static const colorSurface2 = Color(0xFFF3F2F1);
  static const colorSurface3 = Color(0xFFE5E3E1);
  static const colorField = Color(0xFFFFFFFF);
  static const colorTopbar = Color(0xD1FFFFFF);
  static const colorSidebar = Color(0xFFF3F2F1);
  static const colorOverlaySurface = Color(0xFFFFFFFF);
  static const colorBorder = Color(0xFFB1B4B6);
  static const colorBorderStrong = Color(0xFF0B0C0C);
  static const colorCardBorder = Color(0xFFB1B4B6);
  static const colorText = Color(0xFF0B0C0C);
  static const colorTextMuted = Color(0xFF45484B);
  static const colorTextSubtle = Color(0xFF505A5F);
  static const colorLink = Color(0xFF1D4F9C);
  static const colorPrimary = Color(0xFF00703C);
  static const colorPrimaryHover = Color(0xFF005A30);
  static const colorOnPrimary = Color(0xFFFFFFFF);
  static const colorPrimarySoft = Color(0x1A00703C);
  static const colorSecondaryContainer = Color(0xFFE8F1F8);
  static const colorOnSecondaryContainer = Color(0xFF0B3F75);
  static const colorSuccess = Color(0xFF00703C);
  static const colorSuccessSoft = Color(0x1F00703C);
  static const colorWarning = Color(0xFF8A4B00);
  static const colorWarningSoft = Color(0x1F8A4B00);
  static const colorDanger = Color(0xFFBD2F19);
  static const colorDangerSoft = Color(0x1AD4351C);
  static const colorOnDanger = Color(0xFFFFFFFF);
  static const colorFocus = Color(0xFFFFDD00);
  static const colorFocusSoft = Color(0x4CFFDD00);
  static const colorHover = Color(0x0A0B0C0C);
  static const colorHoverSolid = Color(0xFFF3F2F1);
  static const colorSelected = Color(0x1400703C);
  static const colorSelection = Color(0x2E00703C);
  static const colorScrim = Color(0x660B0C0C);
  static const colorTooltip = Color(0xFF0B0C0C);
  static const colorOnTooltip = Color(0xFFFFFFFF);
  static const colorToast = Color(0xFF0B0C0C);
  static const colorOnToast = Color(0xFFFFFFFF);
  static const colorToastAction = Color(0xFFFFDD00);
  static const colorOnFocus = Color(0xFF0B0C0C);
  static const colorPrimaryText = Color(0xFF00703C);
  static const darkColorBg = Color(0xFF0B0C0C);
  static const darkColorSurface = Color(0xFF151616);
  static const darkColorSurface2 = Color(0xFF1F2121);
  static const darkColorSurface3 = Color(0xFF2C2E2E);
  static const darkColorField = Color(0xFF151616);
  static const darkColorTopbar = Color(0xD10B0C0C);
  static const darkColorSidebar = Color(0xFF0B0C0C);
  static const darkColorOverlaySurface = Color(0xFF151616);
  static const darkColorBorder = Color(0xFF505A5F);
  static const darkColorBorderStrong = Color(0xFFF3F2F1);
  static const darkColorCardBorder = Color(0xFF505A5F);
  static const darkColorText = Color(0xFFF3F2F1);
  static const darkColorTextMuted = Color(0xFFC7CACC);
  static const darkColorTextSubtle = Color(0xFFA4AAAD);
  static const darkColorLink = Color(0xFF8DB8F2);
  static const darkColorPrimary = Color(0xFF3FBF7F);
  static const darkColorPrimaryHover = Color(0xFF64D296);
  static const darkColorOnPrimary = Color(0xFF0B0C0C);
  static const darkColorPrimarySoft = Color(0x293FBF7F);
  static const darkColorSecondaryContainer = Color(0xFF13283F);
  static const darkColorOnSecondaryContainer = Color(0xFFBFD7F5);
  static const darkColorSuccess = Color(0xFF3FBF7F);
  static const darkColorSuccessSoft = Color(0x243FBF7F);
  static const darkColorWarning = Color(0xFFFFB84D);
  static const darkColorWarningSoft = Color(0x24FFB84D);
  static const darkColorDanger = Color(0xFFFF6F5C);
  static const darkColorDangerSoft = Color(0x24FF6F5C);
  static const darkColorOnDanger = Color(0xFF0B0C0C);
  static const darkColorFocus = Color(0xFFFFDD00);
  static const darkColorFocusSoft = Color(0x4CFFDD00);
  static const darkColorHover = Color(0x0DF3F2F1);
  static const darkColorHoverSolid = Color(0xFF1F2121);
  static const darkColorSelected = Color(0x243FBF7F);
  static const darkColorSelection = Color(0x4C3FBF7F);
  static const darkColorScrim = Color(0x99000000);
  static const darkColorTooltip = Color(0xFFF3F2F1);
  static const darkColorOnTooltip = Color(0xFF0B0C0C);
  static const darkColorToast = Color(0xFF2C2E2E);
  static const darkColorOnToast = Color(0xFFF3F2F1);
  static const darkColorToastAction = Color(0xFFFFDD00);
  static const darkColorOnFocus = Color(0xFF0B0C0C);
  static const darkColorPrimaryText = Color(0xFF3FBF7F);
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
