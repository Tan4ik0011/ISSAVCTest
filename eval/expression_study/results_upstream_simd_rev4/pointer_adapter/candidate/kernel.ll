; ModuleID = '/app/eval/expression_study/results_upstream_simd_rev4/pointer_adapter/candidate/kernel.cpp'
source_filename = "/app/eval/expression_study/results_upstream_simd_rev4/pointer_adapter/candidate/kernel.cpp"
target datalayout = "e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-f80:128-n8:16:32:64-S128"
target triple = "x86_64-pc-linux-gnu"

@a = dso_local local_unnamed_addr global float* null, align 8
@b = dso_local local_unnamed_addr global float* null, align 8
@c = dso_local local_unnamed_addr global float* null, align 8
@d = dso_local local_unnamed_addr global float* null, align 8
@e = dso_local local_unnamed_addr global float* null, align 8
@tsvc_observed_scalar = dso_local local_unnamed_addr global float 0.000000e+00, align 4

; Function Attrs: mustprogress nofree norecurse nosync nounwind uwtable
define dso_local noundef float @_Z4s319v() local_unnamed_addr #0 !dbg !9 {
  %1 = load float*, float** @c, align 8, !tbaa !13
  %2 = load float*, float** @d, align 8, !tbaa !13
  %3 = load float*, float** @a, align 8, !tbaa !13
  %4 = load float*, float** @e, align 8, !tbaa !13
  %5 = load float*, float** @b, align 8, !tbaa !13
  %6 = getelementptr float, float* %3, i64 32000, !dbg !17
  %7 = getelementptr float, float* %5, i64 32000, !dbg !17
  %8 = getelementptr float, float* %1, i64 32000, !dbg !17
  %9 = getelementptr float, float* %2, i64 32000, !dbg !17
  %10 = getelementptr float, float* %4, i64 32000, !dbg !17
  %11 = icmp ult float* %3, %7, !dbg !17
  %12 = icmp ult float* %5, %6, !dbg !17
  %13 = and i1 %11, %12, !dbg !17
  %14 = icmp ult float* %3, %8, !dbg !17
  %15 = icmp ult float* %1, %6, !dbg !17
  %16 = and i1 %14, %15, !dbg !17
  %17 = or i1 %13, %16, !dbg !17
  %18 = icmp ult float* %3, %9, !dbg !17
  %19 = icmp ult float* %2, %6, !dbg !17
  %20 = and i1 %18, %19, !dbg !17
  %21 = or i1 %17, %20, !dbg !17
  %22 = icmp ult float* %3, %10, !dbg !17
  %23 = icmp ult float* %4, %6, !dbg !17
  %24 = and i1 %22, %23, !dbg !17
  %25 = or i1 %21, %24, !dbg !17
  %26 = icmp ult float* %5, %8, !dbg !17
  %27 = icmp ult float* %1, %7, !dbg !17
  %28 = and i1 %26, %27, !dbg !17
  %29 = or i1 %25, %28, !dbg !17
  %30 = icmp ult float* %5, %9, !dbg !17
  %31 = icmp ult float* %2, %7, !dbg !17
  %32 = and i1 %30, %31, !dbg !17
  %33 = or i1 %29, %32, !dbg !17
  %34 = icmp ult float* %5, %10, !dbg !17
  %35 = icmp ult float* %4, %7, !dbg !17
  %36 = and i1 %34, %35, !dbg !17
  %37 = or i1 %33, %36, !dbg !17
  br i1 %37, label %77, label %38, !dbg !17

38:                                               ; preds = %0, %38
  %39 = phi i64 [ %74, %38 ], [ 0, %0 ], !dbg !18
  %40 = getelementptr inbounds float, float* %1, i64 %39, !dbg !18
  %41 = bitcast float* %40 to <8 x float>*, !dbg !19
  %42 = load <8 x float>, <8 x float>* %41, align 4, !dbg !19, !tbaa !20, !alias.scope !22
  %43 = getelementptr inbounds float, float* %40, i64 8, !dbg !19
  %44 = bitcast float* %43 to <8 x float>*, !dbg !19
  %45 = load <8 x float>, <8 x float>* %44, align 4, !dbg !19, !tbaa !20, !alias.scope !22
  %46 = getelementptr inbounds float, float* %2, i64 %39, !dbg !18
  %47 = bitcast float* %46 to <8 x float>*, !dbg !25
  %48 = load <8 x float>, <8 x float>* %47, align 4, !dbg !25, !tbaa !20, !alias.scope !26
  %49 = getelementptr inbounds float, float* %46, i64 8, !dbg !25
  %50 = bitcast float* %49 to <8 x float>*, !dbg !25
  %51 = load <8 x float>, <8 x float>* %50, align 4, !dbg !25, !tbaa !20, !alias.scope !26
  %52 = fadd <8 x float> %42, %48, !dbg !28
  %53 = fadd <8 x float> %45, %51, !dbg !28
  %54 = getelementptr inbounds float, float* %3, i64 %39, !dbg !18
  %55 = bitcast float* %54 to <8 x float>*, !dbg !29
  store <8 x float> %52, <8 x float>* %55, align 4, !dbg !29, !tbaa !20, !alias.scope !30, !noalias !32
  %56 = getelementptr inbounds float, float* %54, i64 8, !dbg !29
  %57 = bitcast float* %56 to <8 x float>*, !dbg !29
  store <8 x float> %53, <8 x float>* %57, align 4, !dbg !29, !tbaa !20, !alias.scope !30, !noalias !32
  %58 = bitcast float* %40 to <8 x float>*, !dbg !35
  %59 = load <8 x float>, <8 x float>* %58, align 4, !dbg !35, !tbaa !20, !alias.scope !22
  %60 = bitcast float* %43 to <8 x float>*, !dbg !35
  %61 = load <8 x float>, <8 x float>* %60, align 4, !dbg !35, !tbaa !20, !alias.scope !22
  %62 = getelementptr inbounds float, float* %4, i64 %39, !dbg !18
  %63 = bitcast float* %62 to <8 x float>*, !dbg !36
  %64 = load <8 x float>, <8 x float>* %63, align 4, !dbg !36, !tbaa !20, !alias.scope !37
  %65 = getelementptr inbounds float, float* %62, i64 8, !dbg !36
  %66 = bitcast float* %65 to <8 x float>*, !dbg !36
  %67 = load <8 x float>, <8 x float>* %66, align 4, !dbg !36, !tbaa !20, !alias.scope !37
  %68 = fadd <8 x float> %59, %64, !dbg !38
  %69 = fadd <8 x float> %61, %67, !dbg !38
  %70 = getelementptr inbounds float, float* %5, i64 %39, !dbg !18
  %71 = bitcast float* %70 to <8 x float>*, !dbg !39
  store <8 x float> %68, <8 x float>* %71, align 4, !dbg !39, !tbaa !20, !alias.scope !40, !noalias !41
  %72 = getelementptr inbounds float, float* %70, i64 8, !dbg !39
  %73 = bitcast float* %72 to <8 x float>*, !dbg !39
  store <8 x float> %69, <8 x float>* %73, align 4, !dbg !39, !tbaa !20, !alias.scope !40, !noalias !41
  %74 = add nuw i64 %39, 16, !dbg !18
  %75 = icmp eq i64 %74, 32000, !dbg !18
  br i1 %75, label %76, label %38, !dbg !18, !llvm.loop !42

76:                                               ; preds = %38, %77
  br label %105, !dbg !46

77:                                               ; preds = %0, %77
  %78 = phi i64 [ %102, %77 ], [ 0, %0 ]
  %79 = getelementptr inbounds float, float* %1, i64 %78, !dbg !19
  %80 = load float, float* %79, align 4, !dbg !19, !tbaa !20
  %81 = getelementptr inbounds float, float* %2, i64 %78, !dbg !25
  %82 = load float, float* %81, align 4, !dbg !25, !tbaa !20
  %83 = fadd float %80, %82, !dbg !28
  %84 = getelementptr inbounds float, float* %3, i64 %78, !dbg !47
  store float %83, float* %84, align 4, !dbg !29, !tbaa !20
  %85 = load float, float* %79, align 4, !dbg !35, !tbaa !20
  %86 = getelementptr inbounds float, float* %4, i64 %78, !dbg !36
  %87 = load float, float* %86, align 4, !dbg !36, !tbaa !20
  %88 = fadd float %85, %87, !dbg !38
  %89 = getelementptr inbounds float, float* %5, i64 %78, !dbg !48
  store float %88, float* %89, align 4, !dbg !39, !tbaa !20
  %90 = or i64 %78, 1, !dbg !18
  %91 = getelementptr inbounds float, float* %1, i64 %90, !dbg !19
  %92 = load float, float* %91, align 4, !dbg !19, !tbaa !20
  %93 = getelementptr inbounds float, float* %2, i64 %90, !dbg !25
  %94 = load float, float* %93, align 4, !dbg !25, !tbaa !20
  %95 = fadd float %92, %94, !dbg !28
  %96 = getelementptr inbounds float, float* %3, i64 %90, !dbg !47
  store float %95, float* %96, align 4, !dbg !29, !tbaa !20
  %97 = load float, float* %91, align 4, !dbg !35, !tbaa !20
  %98 = getelementptr inbounds float, float* %4, i64 %90, !dbg !36
  %99 = load float, float* %98, align 4, !dbg !36, !tbaa !20
  %100 = fadd float %97, %99, !dbg !38
  %101 = getelementptr inbounds float, float* %5, i64 %90, !dbg !48
  store float %100, float* %101, align 4, !dbg !39, !tbaa !20
  %102 = add nuw nsw i64 %78, 2, !dbg !18
  %103 = icmp eq i64 %102, 32000, !dbg !49
  br i1 %103, label %76, label %77, !dbg !17, !llvm.loop !50

104:                                              ; preds = %105
  store float %141, float* @tsvc_observed_scalar, align 4, !dbg !51, !tbaa !20
  ret float %141, !dbg !52

105:                                              ; preds = %105, %76
  %106 = phi i64 [ 0, %76 ], [ %142, %105 ]
  %107 = phi float [ 0.000000e+00, %76 ], [ %141, %105 ]
  %108 = getelementptr inbounds float, float* %3, i64 %106, !dbg !53
  %109 = load float, float* %108, align 4, !dbg !53, !tbaa !20
  %110 = fadd float %107, %109, !dbg !54
  %111 = getelementptr inbounds float, float* %5, i64 %106, !dbg !55
  %112 = load float, float* %111, align 4, !dbg !55, !tbaa !20
  %113 = fadd float %110, %112, !dbg !56
  %114 = add nuw nsw i64 %106, 1, !dbg !57
  %115 = getelementptr inbounds float, float* %3, i64 %114, !dbg !53
  %116 = load float, float* %115, align 4, !dbg !53, !tbaa !20
  %117 = fadd float %113, %116, !dbg !54
  %118 = getelementptr inbounds float, float* %5, i64 %114, !dbg !55
  %119 = load float, float* %118, align 4, !dbg !55, !tbaa !20
  %120 = fadd float %117, %119, !dbg !56
  %121 = add nuw nsw i64 %106, 2, !dbg !57
  %122 = getelementptr inbounds float, float* %3, i64 %121, !dbg !53
  %123 = load float, float* %122, align 4, !dbg !53, !tbaa !20
  %124 = fadd float %120, %123, !dbg !54
  %125 = getelementptr inbounds float, float* %5, i64 %121, !dbg !55
  %126 = load float, float* %125, align 4, !dbg !55, !tbaa !20
  %127 = fadd float %124, %126, !dbg !56
  %128 = add nuw nsw i64 %106, 3, !dbg !57
  %129 = getelementptr inbounds float, float* %3, i64 %128, !dbg !53
  %130 = load float, float* %129, align 4, !dbg !53, !tbaa !20
  %131 = fadd float %127, %130, !dbg !54
  %132 = getelementptr inbounds float, float* %5, i64 %128, !dbg !55
  %133 = load float, float* %132, align 4, !dbg !55, !tbaa !20
  %134 = fadd float %131, %133, !dbg !56
  %135 = add nuw nsw i64 %106, 4, !dbg !57
  %136 = getelementptr inbounds float, float* %3, i64 %135, !dbg !53
  %137 = load float, float* %136, align 4, !dbg !53, !tbaa !20
  %138 = fadd float %134, %137, !dbg !54
  %139 = getelementptr inbounds float, float* %5, i64 %135, !dbg !55
  %140 = load float, float* %139, align 4, !dbg !55, !tbaa !20
  %141 = fadd float %138, %140, !dbg !56
  %142 = add nuw nsw i64 %106, 5, !dbg !57
  %143 = icmp eq i64 %142, 32000, !dbg !58
  br i1 %143, label %104, label %105, !dbg !46, !llvm.loop !59
}

attributes #0 = { mustprogress nofree norecurse nosync nounwind uwtable "frame-pointer"="none" "min-legal-vector-width"="0" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+avx,+avx2,+crc32,+cx8,+fxsr,+mmx,+popcnt,+sse,+sse2,+sse3,+sse4.1,+sse4.2,+ssse3,+x87,+xsave" "tune-cpu"="generic" }

!llvm.dbg.cu = !{!0}
!llvm.module.flags = !{!2, !3, !4, !5, !6, !7}
!llvm.ident = !{!8}

!0 = distinct !DICompileUnit(language: DW_LANG_C_plus_plus_14, file: !1, producer: "Debian clang version 14.0.6", isOptimized: true, runtimeVersion: 0, emissionKind: LineTablesOnly, splitDebugInlining: false, nameTableKind: None)
!1 = !DIFile(filename: "/app/eval/expression_study/results_upstream_simd_rev4/pointer_adapter/candidate/kernel.cpp", directory: "/app/eval/expression_study/results_upstream_simd_rev4/pointer_adapter/candidate", checksumkind: CSK_MD5, checksum: "88dc49742ff478580941073aa35f2e6d")
!2 = !{i32 7, !"Dwarf Version", i32 5}
!3 = !{i32 2, !"Debug Info Version", i32 3}
!4 = !{i32 1, !"wchar_size", i32 4}
!5 = !{i32 7, !"PIC Level", i32 2}
!6 = !{i32 7, !"PIE Level", i32 2}
!7 = !{i32 7, !"uwtable", i32 1}
!8 = !{!"Debian clang version 14.0.6"}
!9 = distinct !DISubprogram(name: "s319", scope: !10, file: !10, line: 6, type: !11, scopeLine: 6, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, retainedNodes: !12)
!10 = !DIFile(filename: "kernel.cpp", directory: "/app/eval/expression_study/results_upstream_simd_rev4/pointer_adapter/candidate", checksumkind: CSK_MD5, checksum: "88dc49742ff478580941073aa35f2e6d")
!11 = !DISubroutineType(types: !12)
!12 = !{}
!13 = !{!14, !14, i64 0}
!14 = !{!"any pointer", !15, i64 0}
!15 = !{!"omnipotent char", !16, i64 0}
!16 = !{!"Simple C++ TBAA"}
!17 = !DILocation(line: 9, column: 1, scope: !9)
!18 = !DILocation(line: 9, column: 30, scope: !9)
!19 = !DILocation(line: 10, column: 10, scope: !9)
!20 = !{!21, !21, i64 0}
!21 = !{!"float", !15, i64 0}
!22 = !{!23}
!23 = distinct !{!23, !24}
!24 = distinct !{!24, !"LVerDomain"}
!25 = !DILocation(line: 10, column: 17, scope: !9)
!26 = !{!27}
!27 = distinct !{!27, !24}
!28 = !DILocation(line: 10, column: 15, scope: !9)
!29 = !DILocation(line: 10, column: 8, scope: !9)
!30 = !{!31}
!31 = distinct !{!31, !24}
!32 = !{!33, !23, !27, !34}
!33 = distinct !{!33, !24}
!34 = distinct !{!34, !24}
!35 = !DILocation(line: 11, column: 10, scope: !9)
!36 = !DILocation(line: 11, column: 17, scope: !9)
!37 = !{!34}
!38 = !DILocation(line: 11, column: 15, scope: !9)
!39 = !DILocation(line: 11, column: 8, scope: !9)
!40 = !{!33}
!41 = !{!23, !27, !34}
!42 = distinct !{!42, !17, !43, !44, !45}
!43 = !DILocation(line: 12, column: 1, scope: !9)
!44 = !{!"llvm.loop.mustprogress"}
!45 = !{!"llvm.loop.isvectorized", i32 1}
!46 = !DILocation(line: 13, column: 1, scope: !9)
!47 = !DILocation(line: 10, column: 3, scope: !9)
!48 = !DILocation(line: 11, column: 3, scope: !9)
!49 = !DILocation(line: 9, column: 19, scope: !9)
!50 = distinct !{!50, !17, !43, !44, !45}
!51 = !DILocation(line: 17, column: 26, scope: !9)
!52 = !DILocation(line: 18, column: 5, scope: !9)
!53 = !DILocation(line: 14, column: 10, scope: !9)
!54 = !DILocation(line: 14, column: 7, scope: !9)
!55 = !DILocation(line: 15, column: 10, scope: !9)
!56 = !DILocation(line: 15, column: 7, scope: !9)
!57 = !DILocation(line: 13, column: 30, scope: !9)
!58 = !DILocation(line: 13, column: 19, scope: !9)
!59 = distinct !{!59, !46, !60, !44}
!60 = !DILocation(line: 16, column: 1, scope: !9)
