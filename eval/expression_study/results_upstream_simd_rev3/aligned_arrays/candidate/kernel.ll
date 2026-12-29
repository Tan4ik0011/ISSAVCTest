; ModuleID = '/app/eval/expression_study/results_upstream_simd_rev3/aligned_arrays/candidate/kernel.cpp'
source_filename = "/app/eval/expression_study/results_upstream_simd_rev3/aligned_arrays/candidate/kernel.cpp"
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
  br label %1, !dbg !13

1:                                                ; preds = %1, %0
  %2 = phi i64 [ 0, %0 ], [ %33, %1 ], !dbg !14
  %3 = getelementptr inbounds [32000 x float], [32000 x float]* @c, i64 0, i64 %2, !dbg !14
  %4 = bitcast float* %3 to <8 x float>*, !dbg !15
  %5 = load <8 x float>, <8 x float>* %4, align 32, !dbg !15, !tbaa !16
  %6 = getelementptr inbounds float, float* %3, i64 8, !dbg !15
  %7 = bitcast float* %6 to <8 x float>*, !dbg !15
  %8 = load <8 x float>, <8 x float>* %7, align 32, !dbg !15, !tbaa !16
  %9 = getelementptr inbounds [32000 x float], [32000 x float]* @d, i64 0, i64 %2, !dbg !14
  %10 = bitcast float* %9 to <8 x float>*, !dbg !20
  %11 = load <8 x float>, <8 x float>* %10, align 32, !dbg !20, !tbaa !16
  %12 = getelementptr inbounds float, float* %9, i64 8, !dbg !20
  %13 = bitcast float* %12 to <8 x float>*, !dbg !20
  %14 = load <8 x float>, <8 x float>* %13, align 32, !dbg !20, !tbaa !16
  %15 = fadd <8 x float> %5, %11, !dbg !21
  %16 = fadd <8 x float> %8, %14, !dbg !21
  %17 = getelementptr inbounds [32000 x float], [32000 x float]* @a, i64 0, i64 %2, !dbg !14
  %18 = bitcast float* %17 to <8 x float>*, !dbg !22
  store <8 x float> %15, <8 x float>* %18, align 32, !dbg !22, !tbaa !16
  %19 = getelementptr inbounds float, float* %17, i64 8, !dbg !22
  %20 = bitcast float* %19 to <8 x float>*, !dbg !22
  store <8 x float> %16, <8 x float>* %20, align 32, !dbg !22, !tbaa !16
  %21 = getelementptr inbounds [32000 x float], [32000 x float]* @e, i64 0, i64 %2, !dbg !14
  %22 = bitcast float* %21 to <8 x float>*, !dbg !23
  %23 = load <8 x float>, <8 x float>* %22, align 32, !dbg !23, !tbaa !16
  %24 = getelementptr inbounds float, float* %21, i64 8, !dbg !23
  %25 = bitcast float* %24 to <8 x float>*, !dbg !23
  %26 = load <8 x float>, <8 x float>* %25, align 32, !dbg !23, !tbaa !16
  %27 = fadd <8 x float> %5, %23, !dbg !24
  %28 = fadd <8 x float> %8, %26, !dbg !24
  %29 = getelementptr inbounds [32000 x float], [32000 x float]* @b, i64 0, i64 %2, !dbg !14
  %30 = bitcast float* %29 to <8 x float>*, !dbg !25
  store <8 x float> %27, <8 x float>* %30, align 32, !dbg !25, !tbaa !16
  %31 = getelementptr inbounds float, float* %29, i64 8, !dbg !25
  %32 = bitcast float* %31 to <8 x float>*, !dbg !25
  store <8 x float> %28, <8 x float>* %32, align 32, !dbg !25, !tbaa !16
  %33 = add nuw i64 %2, 16, !dbg !14
  %34 = icmp eq i64 %33, 32000, !dbg !14
  br i1 %34, label %36, label %1, !dbg !14, !llvm.loop !26

35:                                               ; preds = %36
  store float %51, float* @tsvc_observed_scalar, align 4, !dbg !30, !tbaa !16
  ret float %51, !dbg !31

36:                                               ; preds = %1, %36
  %37 = phi i64 [ %52, %36 ], [ 0, %1 ]
  %38 = phi float [ %51, %36 ], [ 0.000000e+00, %1 ]
  %39 = getelementptr inbounds [32000 x float], [32000 x float]* @a, i64 0, i64 %37, !dbg !32
  %40 = load float, float* %39, align 8, !dbg !32, !tbaa !16
  %41 = fadd float %38, %40, !dbg !33
  %42 = getelementptr inbounds [32000 x float], [32000 x float]* @b, i64 0, i64 %37, !dbg !34
  %43 = load float, float* %42, align 8, !dbg !34, !tbaa !16
  %44 = fadd float %41, %43, !dbg !35
  %45 = or i64 %37, 1, !dbg !36
  %46 = getelementptr inbounds [32000 x float], [32000 x float]* @a, i64 0, i64 %45, !dbg !32
  %47 = load float, float* %46, align 4, !dbg !32, !tbaa !16
  %48 = fadd float %44, %47, !dbg !33
  %49 = getelementptr inbounds [32000 x float], [32000 x float]* @b, i64 0, i64 %45, !dbg !34
  %50 = load float, float* %49, align 4, !dbg !34, !tbaa !16
  %51 = fadd float %48, %50, !dbg !35
  %52 = add nuw nsw i64 %37, 2, !dbg !36
  %53 = icmp eq i64 %52, 32000, !dbg !37
  br i1 %53, label %35, label %36, !dbg !38, !llvm.loop !39
}

attributes #0 = { mustprogress nofree norecurse nosync nounwind uwtable "frame-pointer"="none" "min-legal-vector-width"="0" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+avx,+avx2,+crc32,+cx8,+fxsr,+mmx,+popcnt,+sse,+sse2,+sse3,+sse4.1,+sse4.2,+ssse3,+x87,+xsave" "tune-cpu"="generic" }

!llvm.dbg.cu = !{!0}
!llvm.module.flags = !{!2, !3, !4, !5, !6, !7}
!llvm.ident = !{!8}

!0 = distinct !DICompileUnit(language: DW_LANG_C_plus_plus_14, file: !1, producer: "Debian clang version 14.0.6", isOptimized: true, runtimeVersion: 0, emissionKind: LineTablesOnly, splitDebugInlining: false, nameTableKind: None)
!1 = !DIFile(filename: "/app/eval/expression_study/results_upstream_simd_rev3/aligned_arrays/candidate/kernel.cpp", directory: "/app/eval/expression_study/results_upstream_simd_rev3/aligned_arrays/candidate", checksumkind: CSK_MD5, checksum: "e9a292bdd203b5800b5518437f2b2794")
!2 = !{i32 7, !"Dwarf Version", i32 5}
!3 = !{i32 2, !"Debug Info Version", i32 3}
!4 = !{i32 1, !"wchar_size", i32 4}
!5 = !{i32 7, !"PIC Level", i32 2}
!6 = !{i32 7, !"PIE Level", i32 2}
!7 = !{i32 7, !"uwtable", i32 1}
!8 = !{!"Debian clang version 14.0.6"}
!9 = distinct !DISubprogram(name: "s319", scope: !10, file: !10, line: 6, type: !11, scopeLine: 6, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, retainedNodes: !12)
!10 = !DIFile(filename: "kernel.cpp", directory: "/app/eval/expression_study/results_upstream_simd_rev3/aligned_arrays/candidate", checksumkind: CSK_MD5, checksum: "e9a292bdd203b5800b5518437f2b2794")
!11 = !DISubroutineType(types: !12)
!12 = !{}
!13 = !DILocation(line: 9, column: 1, scope: !9)
!14 = !DILocation(line: 9, column: 30, scope: !9)
!15 = !DILocation(line: 10, column: 10, scope: !9)
!16 = !{!17, !17, i64 0}
!17 = !{!"float", !18, i64 0}
!18 = !{!"omnipotent char", !19, i64 0}
!19 = !{!"Simple C++ TBAA"}
!20 = !DILocation(line: 10, column: 17, scope: !9)
!21 = !DILocation(line: 10, column: 15, scope: !9)
!22 = !DILocation(line: 10, column: 8, scope: !9)
!23 = !DILocation(line: 11, column: 17, scope: !9)
!24 = !DILocation(line: 11, column: 15, scope: !9)
!25 = !DILocation(line: 11, column: 8, scope: !9)
!26 = distinct !{!26, !13, !27, !28, !29}
!27 = !DILocation(line: 12, column: 1, scope: !9)
!28 = !{!"llvm.loop.mustprogress"}
!29 = !{!"llvm.loop.isvectorized", i32 1}
!30 = !DILocation(line: 17, column: 26, scope: !9)
!31 = !DILocation(line: 18, column: 5, scope: !9)
!32 = !DILocation(line: 14, column: 10, scope: !9)
!33 = !DILocation(line: 14, column: 7, scope: !9)
!34 = !DILocation(line: 15, column: 10, scope: !9)
!35 = !DILocation(line: 15, column: 7, scope: !9)
!36 = !DILocation(line: 13, column: 30, scope: !9)
!37 = !DILocation(line: 13, column: 19, scope: !9)
!38 = !DILocation(line: 13, column: 1, scope: !9)
!39 = distinct !{!39, !38, !40, !28}
!40 = !DILocation(line: 16, column: 1, scope: !9)
