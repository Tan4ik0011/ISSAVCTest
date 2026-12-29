; ModuleID = '/app/eval/expression_study/results_upstream_simd_rev3/aligned_arrays/original/kernel.cpp'
source_filename = "/app/eval/expression_study/results_upstream_simd_rev3/aligned_arrays/original/kernel.cpp"
target datalayout = "e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-f80:128-n8:16:32:64-S128"
target triple = "x86_64-pc-linux-gnu"

@a = dso_local local_unnamed_addr global [32000 x float] zeroinitializer, align 32
@b = dso_local local_unnamed_addr global [32000 x float] zeroinitializer, align 32
@c = dso_local local_unnamed_addr global [32000 x float] zeroinitializer, align 32
@d = dso_local local_unnamed_addr global [32000 x float] zeroinitializer, align 32
@e = dso_local local_unnamed_addr global [32000 x float] zeroinitializer, align 32
@tsvc_observed_scalar = dso_local local_unnamed_addr global float 0.000000e+00, align 4

; Function Attrs: mustprogress nofree norecurse nosync nounwind uwtable
define dso_local noundef float @_Z4s319v() local_unnamed_addr #0 !dbg !9 {
  br label %2, !dbg !13

1:                                                ; preds = %2
  store float %16, float* @tsvc_observed_scalar, align 4, !dbg !14, !tbaa !15
  ret float %16, !dbg !19

2:                                                ; preds = %0, %2
  %3 = phi i64 [ 0, %0 ], [ %17, %2 ]
  %4 = phi float [ 0.000000e+00, %0 ], [ %16, %2 ]
  %5 = getelementptr inbounds [32000 x float], [32000 x float]* @c, i64 0, i64 %3, !dbg !20
  %6 = load float, float* %5, align 4, !dbg !20, !tbaa !15
  %7 = getelementptr inbounds [32000 x float], [32000 x float]* @d, i64 0, i64 %3, !dbg !21
  %8 = load float, float* %7, align 4, !dbg !21, !tbaa !15
  %9 = fadd float %6, %8, !dbg !22
  %10 = getelementptr inbounds [32000 x float], [32000 x float]* @a, i64 0, i64 %3, !dbg !23
  store float %9, float* %10, align 4, !dbg !24, !tbaa !15
  %11 = fadd float %4, %9, !dbg !25
  %12 = getelementptr inbounds [32000 x float], [32000 x float]* @e, i64 0, i64 %3, !dbg !26
  %13 = load float, float* %12, align 4, !dbg !26, !tbaa !15
  %14 = fadd float %6, %13, !dbg !27
  %15 = getelementptr inbounds [32000 x float], [32000 x float]* @b, i64 0, i64 %3, !dbg !28
  store float %14, float* %15, align 4, !dbg !29, !tbaa !15
  %16 = fadd float %11, %14, !dbg !30
  %17 = add nuw nsw i64 %3, 1, !dbg !31
  %18 = icmp eq i64 %17, 32000, !dbg !32
  br i1 %18, label %1, label %2, !dbg !13, !llvm.loop !33
}

attributes #0 = { mustprogress nofree norecurse nosync nounwind uwtable "frame-pointer"="none" "min-legal-vector-width"="0" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+avx,+avx2,+crc32,+cx8,+fxsr,+mmx,+popcnt,+sse,+sse2,+sse3,+sse4.1,+sse4.2,+ssse3,+x87,+xsave" "tune-cpu"="generic" }

!llvm.dbg.cu = !{!0}
!llvm.module.flags = !{!2, !3, !4, !5, !6, !7}
!llvm.ident = !{!8}

!0 = distinct !DICompileUnit(language: DW_LANG_C_plus_plus_14, file: !1, producer: "Debian clang version 14.0.6", isOptimized: true, runtimeVersion: 0, emissionKind: LineTablesOnly, splitDebugInlining: false, nameTableKind: None)
!1 = !DIFile(filename: "/app/eval/expression_study/results_upstream_simd_rev3/aligned_arrays/original/kernel.cpp", directory: "/app/eval/expression_study/results_upstream_simd_rev3/aligned_arrays/original", checksumkind: CSK_MD5, checksum: "4e66ab8942fabc83342b19fb96f0e979")
!2 = !{i32 7, !"Dwarf Version", i32 5}
!3 = !{i32 2, !"Debug Info Version", i32 3}
!4 = !{i32 1, !"wchar_size", i32 4}
!5 = !{i32 7, !"PIC Level", i32 2}
!6 = !{i32 7, !"PIE Level", i32 2}
!7 = !{i32 7, !"uwtable", i32 1}
!8 = !{!"Debian clang version 14.0.6"}
!9 = distinct !DISubprogram(name: "s319", scope: !10, file: !10, line: 6, type: !11, scopeLine: 6, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, retainedNodes: !12)
!10 = !DIFile(filename: "kernel.cpp", directory: "/app/eval/expression_study/results_upstream_simd_rev3/aligned_arrays/original", checksumkind: CSK_MD5, checksum: "4e66ab8942fabc83342b19fb96f0e979")
!11 = !DISubroutineType(types: !12)
!12 = !{}
!13 = !DILocation(line: 9, column: 1, scope: !9)
!14 = !DILocation(line: 15, column: 26, scope: !9)
!15 = !{!16, !16, i64 0}
!16 = !{!"float", !17, i64 0}
!17 = !{!"omnipotent char", !18, i64 0}
!18 = !{!"Simple C++ TBAA"}
!19 = !DILocation(line: 16, column: 5, scope: !9)
!20 = !DILocation(line: 10, column: 20, scope: !9)
!21 = !DILocation(line: 10, column: 27, scope: !9)
!22 = !DILocation(line: 10, column: 25, scope: !9)
!23 = !DILocation(line: 10, column: 13, scope: !9)
!24 = !DILocation(line: 10, column: 18, scope: !9)
!25 = !DILocation(line: 11, column: 17, scope: !9)
!26 = !DILocation(line: 12, column: 27, scope: !9)
!27 = !DILocation(line: 12, column: 25, scope: !9)
!28 = !DILocation(line: 12, column: 13, scope: !9)
!29 = !DILocation(line: 12, column: 18, scope: !9)
!30 = !DILocation(line: 13, column: 17, scope: !9)
!31 = !DILocation(line: 9, column: 30, scope: !9)
!32 = !DILocation(line: 9, column: 19, scope: !9)
!33 = distinct !{!33, !13, !34, !35}
!34 = !DILocation(line: 14, column: 9, scope: !9)
!35 = !{!"llvm.loop.mustprogress"}
