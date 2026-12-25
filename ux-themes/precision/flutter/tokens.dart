// Precision — UX theme tokens for Flutter, built by scripts/build_ux_themes.py from theme.json.
// The same values as web/tokens.css. Widgets use these constants and the theme below, never a raw Color
// or a Material palette colour.
import 'package:material_ui/material_ui.dart';

class UxTokens {
  static const fontSans = 'Inter';
  static const fontSansFallback = <String>['Segoe UI', 'Roboto'];
  static const fontDisplay = 'Inter Display';
  static const fontDisplayFallback = <String>['Inter'];
  static const fontMono = 'JetBrains Mono';
  static const fontMonoFallback = <String>['SFMono-Regular', 'Menlo'];
  static const wideWidth = 1240.0;
  static const proseWidth = 680.0;
  static const radiusMedia = 16.0;
  static const gaugeValue = 50.0;
  static const textXs = 12.0;
  static const textSm = 13.0;
  static const textMd = 14.0;
  static const textLg = 16.0;
  static const textXl = 20.0;
  static const text2xl = 24.0;
  static const text3xl = 36.0;
  static const weightRegular = 400.0;
  static const weightMedium = 500.0;
  static const weightHeading = 600.0;
  static const weightDisplay = 600.0;
  static const leadingTight = 1.2;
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
  static const radiusXs = 4.0;
  static const radiusSm = 6.0;
  static const radiusMd = 8.0;
  static const radiusLg = 12.0;
  static const radiusFull = 999.0;
  static const radiusControl = 6.0;
  static const radiusCard = 8.0;
  static const radiusDialog = 12.0;
  static const radiusMenu = 8.0;
  static const radiusBadge = 4.0;
  static const radiusAvatar = 999.0;
  static const radiusToast = 8.0;
  static const controlHeightSm = 28.0;
  static const controlHeight = 32.0;
  static const controlHeightLg = 40.0;
  static const rowHeight = 36.0;
  static const topbarHeight = 52.0;
  static const sidebarWidth = 232.0;
  static const contentWidth = 1200.0;
  static const switchWidth = 34.0;
  static const switchHeight = 20.0;
  static const focusWidth = 2.0;
  static const focusOffset = 2.0;
  static const pressScale = 0.98;
  static const enterDistance = 6.0;
  static const enterScale = 0.96;
  static const zSticky = 50.0;
  static const zOverlay = 900.0;
  static const zModal = 1000.0;
  static const colorBg = Color(0xFFFFFFFF);
  static const colorSurface = Color(0xFFFFFFFF);
  static const colorSurface2 = Color(0xFFF4F4F5);
  static const colorSurface3 = Color(0xFFE9E9EC);
  static const colorField = Color(0xFFFFFFFF);
  static const colorTopbar = Color(0xCCFFFFFF);
  static const colorSidebar = Color(0xFFFAFAFA);
  static const colorOverlaySurface = Color(0xF0FFFFFF);
  static const colorBorder = Color(0x14000000);
  static const colorBorderStrong = Color(0x24000000);
  static const colorCardBorder = Color(0x14000000);
  static const colorText = Color(0xFF171717);
  static const colorTextMuted = Color(0xFF565660);
  static const colorTextSubtle = Color(0xFF686870);
  static const colorLink = Color(0xFF5B47E0);
  static const colorPrimary = Color(0xFF6A55F0);
  static const colorPrimaryHover = Color(0xFF5B46E0);
  static const colorOnPrimary = Color(0xFFFFFFFF);
  static const colorPrimarySoft = Color(0x1F6A55F0);
  static const colorSecondaryContainer = Color(0xFFF1EFFE);
  static const colorOnSecondaryContainer = Color(0xFF4434B8);
  static const colorSuccess = Color(0xFF117647);
  static const colorSuccessSoft = Color(0x1F16955A);
  static const colorWarning = Color(0xFF945900);
  static const colorWarningSoft = Color(0x1FB26B00);
  static const colorDanger = Color(0xFFC0292E);
  static const colorDangerSoft = Color(0x1FE5484D);
  static const colorOnDanger = Color(0xFFFFFFFF);
  static const colorFocus = Color(0xFF6A55F0);
  static const colorFocusSoft = Color(0x406A55F0);
  static const colorHover = Color(0x0A000000);
  static const colorHoverSolid = Color(0xFFF7F7F8);
  static const colorSelected = Color(0x0F000000);
  static const colorSelection = Color(0x336A55F0);
  static const colorScrim = Color(0x660A0A0C);
  static const colorTooltip = Color(0xFF18181B);
  static const colorOnTooltip = Color(0xFFFAFAFA);
  static const colorToast = Color(0xFF18181B);
  static const colorOnToast = Color(0xFFFAFAFA);
  static const colorToastAction = Color(0xFFB3A8FF);
  static const colorSheen = Color(0x1FFFFFFF);
  static const colorPrimaryText = Color(0xFF604DDA);
  static const darkColorBg = Color(0xFF0A0A0B);
  static const darkColorSurface = Color(0xFF111113);
  static const darkColorSurface2 = Color(0xFF18181B);
  static const darkColorSurface3 = Color(0xFF222226);
  static const darkColorField = Color(0xFF0F0F11);
  static const darkColorTopbar = Color(0xCC0A0A0B);
  static const darkColorSidebar = Color(0xFF0D0D0F);
  static const darkColorOverlaySurface = Color(0xF0161619);
  static const darkColorBorder = Color(0x14FFFFFF);
  static const darkColorBorderStrong = Color(0x24FFFFFF);
  static const darkColorCardBorder = Color(0x12FFFFFF);
  static const darkColorText = Color(0xFFEDEDEF);
  static const darkColorTextMuted = Color(0xFFA1A1AA);
  static const darkColorTextSubtle = Color(0xFF88888F);
  static const darkColorLink = Color(0xFFB3A8FF);
  static const darkColorPrimary = Color(0xFF7C6AF7);
  static const darkColorPrimaryHover = Color(0xFF8F7FFA);
  static const darkColorOnPrimary = Color(0xFF0A0A0B);
  static const darkColorPrimarySoft = Color(0x297C6AF7);
  static const darkColorSecondaryContainer = Color(0xFF1F1B3A);
  static const darkColorOnSecondaryContainer = Color(0xFFC9C0FF);
  static const darkColorSuccess = Color(0xFF3DD68C);
  static const darkColorSuccessSoft = Color(0x243DD68C);
  static const darkColorWarning = Color(0xFFF5B44A);
  static const darkColorWarningSoft = Color(0x24F5B44A);
  static const darkColorDanger = Color(0xFFF2585D);
  static const darkColorDangerSoft = Color(0x24F2555A);
  static const darkColorOnDanger = Color(0xFF0A0A0B);
  static const darkColorFocus = Color(0xFF8F7FFA);
  static const darkColorFocusSoft = Color(0x597C6AF7);
  static const darkColorHover = Color(0x0DFFFFFF);
  static const darkColorHoverSolid = Color(0xFF1A1A1D);
  static const darkColorSelected = Color(0x14FFFFFF);
  static const darkColorSelection = Color(0x597C6AF7);
  static const darkColorScrim = Color(0x99000000);
  static const darkColorTooltip = Color(0xFFEDEDEF);
  static const darkColorOnTooltip = Color(0xFF0A0A0B);
  static const darkColorToast = Color(0xFF1C1C1F);
  static const darkColorOnToast = Color(0xFFEDEDEF);
  static const darkColorToastAction = Color(0xFFB3A8FF);
  static const darkColorSheen = Color(0x29FFFFFF);
  static const darkColorPrimaryText = Color(0xFF8D7DF8);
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
